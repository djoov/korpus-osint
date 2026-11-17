import { describeProblem } from "../problems";

interface Props {
  code: string;
  detail?: string | null;
  /** Context such as "Last fetch failed". */
  lead?: string;
  /** Warning tone for problems that Korpus retries by itself. */
  tone?: "bad" | "warn";
}

/** A recorded failure in plain language, with the backend's detail and what to do. */
export function ProblemNote({ code, detail, lead, tone = "bad" }: Props) {
  const { title, hint } = describeProblem(code);
  return (
    <div className={`problem problem--${tone}`} role="alert">
      <p className="problem__title">
        {lead ? `${lead}: ` : ""}
        {title}
      </p>
      {detail && <p className="problem__detail">{detail}</p>}
      {hint && <p className="problem__hint">{hint}</p>}
      <p className="problem__code">
        Code <code>{code}</code>
      </p>
    </div>
  );
}
