import { type ReactNode } from "react";

export interface SectionProps {
  id: string;
  title: string;
  description?: ReactNode;
  children: ReactNode;
}

/** A gallery section with an anchor target and heading. */
export function Section({ id, title, description, children }: SectionProps) {
  return (
    <section
      id={id}
      aria-labelledby={`${id}-heading`}
      className="scroll-mt-24 border-t border-line pt-10 pb-16"
    >
      <div className="mb-8 max-w-3xl">
        <h2 id={`${id}-heading`} className="font-display text-display-3 text-fg">
          {title}
        </h2>
        {description && <div className="mt-2 text-body-lg text-fg-muted">{description}</div>}
      </div>
      <div className="flex flex-col gap-10">{children}</div>
    </section>
  );
}

export interface SpecimenProps {
  title: string;
  note?: ReactNode;
  children: ReactNode;
}

/** A labelled group of examples inside a section. */
export function Specimen({ title, note, children }: SpecimenProps) {
  return (
    <div>
      <h3 className="text-body font-semibold text-fg">{title}</h3>
      {note && <p className="mt-1 max-w-3xl text-body-sm text-fg-muted">{note}</p>}
      <div className="mt-4">{children}</div>
    </div>
  );
}
