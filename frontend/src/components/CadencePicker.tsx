import { formatDuration } from "../format";

interface Props {
  id: string;
  options: number[];
  value: number;
  onChange: (seconds: number) => void;
  disabled?: boolean;
}

/** Real time between two simulated hours. */
export function CadencePicker({ id, options, value, onChange, disabled }: Props) {
  return (
    <div className="segmented" role="radiogroup" id={id} aria-label="Cadenza di generazione">
      {options.map((s) => (
        <button
          key={s}
          type="button"
          role="radio"
          aria-checked={s === value}
          className={s === value ? "active" : ""}
          disabled={disabled}
          onClick={() => onChange(s)}
        >
          {formatDuration(s)}
        </button>
      ))}
    </div>
  );
}
