"""A faster code predictor for Qwen3-TTS on NVIDIA GPUs.

For every 80 ms of speech, qwen-tts calls Hugging Face's `generate()` on a small
5-layer network to choose 15 codes. On an RTX 3050 nearly 80% of the time went
there, mostly into Python overhead. The work has the same shape every time, so
it is recorded once as a CUDA graph and replayed.

Weights, arithmetic and sampling (temperature and top-k) are the same as in the
original. Anything this does not cover falls back to the original."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from app.core.logging import get_logger

logger = get_logger(__name__)


class FastCodePredictor:
    def __init__(self, predictor: Any, *, temperature: float, top_k: int, greedy: bool = False) -> None:
        import torch

        self._p = predictor
        self._layers = list(predictor.model.layers)
        self._steps = len(predictor.lm_head)
        self._temperature, self._top_k, self._greedy = temperature, top_k, greedy
        weight = predictor.lm_head[0].weight
        attn = self._layers[0].self_attn
        heads = predictor.config.num_key_value_heads
        length = self._steps + 1  # two start tokens, then one per code except the last
        shape = (len(self._layers), 1, heads, length, attn.head_dim)
        with torch.no_grad():
            self._keys = torch.zeros(shape, dtype=weight.dtype, device=weight.device)
            self._values = torch.zeros_like(self._keys)
            positions = torch.arange(length, device=weight.device)[None]
            self._cos, self._sin = predictor.model.rotary_emb(weight, positions)
            width = predictor.model.codec_embedding[0].weight.shape[1]
            self._input = torch.zeros((1, 2, width), dtype=weight.dtype, device=weight.device)
            for _ in range(2):
                self._run(self._input)
            torch.cuda.synchronize()
            self._graph = torch.cuda.CUDAGraph()
            with torch.cuda.graph(self._graph):
                self._output = self._run(self._input)

    def __call__(self, inputs: Any) -> Any:
        self._input.copy_(inputs)
        self._graph.replay()
        return self._output.clone()

    def _run(self, inputs: Any) -> Any:
        import torch

        model = self._p.model
        codes = []
        x, start = inputs, 0
        for step in range(self._steps):
            hidden = self._forward(self._p.small_to_mtp_projection(x), start)
            code = self._choose(self._p.lm_head[step](hidden[:, -1]))
            codes.append(code)
            start += x.shape[1]
            if step < self._steps - 1:
                x = model.codec_embedding[step](code)
        return torch.cat(codes, dim=1)

    def _forward(self, x: Any, start: int) -> Any:
        import torch.nn.functional as F
        from qwen_tts.core.models.modeling_qwen3_tts import apply_rotary_pos_emb, repeat_kv

        n = x.shape[1]
        end = start + n
        cos, sin = self._cos[:, start:end], self._sin[:, start:end]
        for i, layer in enumerate(self._layers):
            a = layer.self_attn
            h = layer.input_layernorm(x)
            shape = (1, n, -1, a.head_dim)
            q = a.q_norm(a.q_proj(h).view(shape)).transpose(1, 2)
            k = a.k_norm(a.k_proj(h).view(shape)).transpose(1, 2)
            v = a.v_proj(h).view(shape).transpose(1, 2)
            q, k = apply_rotary_pos_emb(q, k, cos, sin)
            self._keys[i, :, :, start:end] = k
            self._values[i, :, :, start:end] = v
            out = F.scaled_dot_product_attention(
                q,
                repeat_kv(self._keys[i, :, :, :end], a.num_key_value_groups),
                repeat_kv(self._values[i, :, :, :end], a.num_key_value_groups),
                is_causal=n > 1,
            )
            x = x + a.o_proj(out.transpose(1, 2).reshape(1, n, -1))
            x = x + layer.mlp(layer.post_attention_layernorm(x))
        return self._p.model.norm(x)

    def _choose(self, logits: Any) -> Any:
        import torch

        if self._greedy:
            return logits.argmax(-1, keepdim=True)
        top, ids = (logits.float() / self._temperature).topk(self._top_k, dim=-1)
        # Gumbel-max: the same distribution as softmax + multinomial, without
        # the check on the CPU that a recorded graph cannot contain.
        noise = -torch.log(-torch.log(torch.rand_like(top).clamp(1e-20, 1 - 1e-7)))
        return ids.gather(-1, (top + noise).argmax(-1, keepdim=True))


def install(model: Any) -> bool:
    """Replace `code_predictor.generate` of a loaded Qwen3TTSModel. False = left as it was."""
    predictor = model.model.talker.code_predictor
    defaults = getattr(model, "generate_defaults", None) or {}
    temperature = float(defaults.get("subtalker_temperature", 0.9))
    top_k = int(defaults.get("subtalker_top_k", 50))
    original = predictor.generate
    try:
        fast = FastCodePredictor(predictor, temperature=temperature, top_k=top_k)
    except Exception as exc:  # noqa: BLE001 - slower speech is better than none
        logger.warning("Fast speech decoding is not available: %s: %s", type(exc).__name__, str(exc)[:200])
        return False

    def generate(inputs_embeds: Any = None, **kw: Any) -> Any:
        same = (
            inputs_embeds is not None
            and tuple(inputs_embeds.shape[:2]) == (1, 2)
            and kw.get("do_sample") is True
            and kw.get("temperature") == temperature
            and kw.get("top_k") == top_k
            and kw.get("top_p") in (None, 1.0)
        )
        if not same:
            return original(inputs_embeds=inputs_embeds, **kw)
        return SimpleNamespace(sequences=fast(inputs_embeds))

    predictor.generate = generate
    return True
