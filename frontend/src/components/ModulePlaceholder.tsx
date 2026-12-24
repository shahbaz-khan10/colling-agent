import { Icon, type IconName } from "@/components/Icon";

/** Empty state for modules that are not built yet. Shows no sample data. */
export function ModulePlaceholder({ icon, description }: { icon: IconName; description: string }) {
  return (
    <div className="flex flex-col items-center rounded-lg border border-dashed border-slate-300 bg-surface px-6 py-16 text-center">
      <div className="flex h-12 w-12 items-center justify-center rounded-full bg-slate-100 text-slate-500">
        <Icon name={icon} className="h-6 w-6" />
      </div>
      <h2 className="mt-4 text-base font-semibold text-slate-900">Not available yet</h2>
      <p className="mt-2 max-w-md text-sm text-slate-600">{description}</p>
      <p className="mt-1 max-w-md text-sm text-slate-500">This module is planned for a later phase.</p>
    </div>
  );
}
