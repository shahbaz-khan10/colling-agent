"""The fixed words of a phone call in Roman Urdu, for a customer who speaks it (or a call set
to start in it). The English words stay in the settings; these follow the same meaning."""

from __future__ import annotations

# Keys as in `EngineConfig`.
ENGINE_TEXTS = {
    "reprompt_text": "Maaf kijiye, kya aap line par hain?",
    "error_text": "Maaf kijiye, mujhe theek se sunai nahi diya. Kya aap dobara bata sakte hain?",
    "ai_error_text": "Maaf kijiye, abhi thori mushkil aa rahi hai. Kya aap dobara bata sakte hain?",
    "clarify_text": "Maaf kijiye, awaaz saaf nahi aayi. Kya aap dobara bata sakte hain?",
    "silence_goodbye_text": (
        "Lagta hai abhi munasib waqt nahi hai, is liye main ijazat chahta hoon. "
        "Aap jab chahein humein call kar sakte hain. Khuda hafiz."
    ),
    "unclear_again_text": (
        "Maaf kijiye, line saaf nahi hai. Agar aasaan ho to bas kahein baad mein call karein, "
        "aur hamara colleague aap ko call kar lega."
    ),
}
FILLERS = ["Ji, ek second.", "Ji, main dekhta hoon.", "Ek lamha."]
TRANSFER_FAILED_LINE = (
    "Maaf kijiye, abhi koi colleague jawab nahi de saka. Maine aap ki darkhwast note kar li hai, "
    "colleague aap ko call kar lega. Tab tak kya main aap ki kisi aur cheez mein madad kar sakta hoon?"
)
RESUMED_LINE = "Intezar ka shukriya. Main aap ki kya madad kar sakta hoon?"
GREETING = "Assalam o Alaikum, main {assistant} bol raha hoon {company} se, main ek AI assistant hoon. Main aap ki kya madad kar sakta hoon?"
RECORDED = " Yeh call record ho rahi hai."
