// Auto-generated parameter editor. Renders one control per key in `params`.
// If the key is present in `param_space` with an array of allowed values, render
// a dropdown of those values; otherwise a text/number input.

export type ParamValues = Record<string, string | number | boolean>;

interface Props {
  params: Record<string, unknown>;
  paramSpace?: Record<string, unknown[]>;
  values: ParamValues;
  onChange: (next: ParamValues) => void;
  disabled?: boolean;
}

function isNumeric(v: unknown): boolean {
  return typeof v === "number" || (typeof v === "string" && v !== "" && !Number.isNaN(Number(v)));
}

export default function ParamEditor({
  params,
  paramSpace,
  values,
  onChange,
  disabled,
}: Props) {
  const keys = Object.keys(params);
  if (keys.length === 0) {
    return <p className="muted">This strategy exposes no editable params.</p>;
  }

  const setValue = (key: string, raw: string, numeric: boolean) => {
    const value: string | number = numeric && raw !== "" ? Number(raw) : raw;
    onChange({ ...values, [key]: value });
  };

  return (
    <div className="grid grid-auto">
      {keys.map((key) => {
        const space = paramSpace?.[key];
        const current = values[key];
        const original = params[key];
        const numeric = isNumeric(original);

        if (Array.isArray(space) && space.length > 0) {
          return (
            <div className="field" key={key}>
              <label>{key}</label>
              <select
                disabled={disabled}
                value={String(current ?? "")}
                onChange={(e) => setValue(key, e.target.value, numeric)}
              >
                {space.map((opt) => (
                  <option key={String(opt)} value={String(opt)}>
                    {String(opt)}
                  </option>
                ))}
              </select>
            </div>
          );
        }

        return (
          <div className="field" key={key}>
            <label>{key}</label>
            <input
              disabled={disabled}
              type={numeric ? "number" : "text"}
              step="any"
              value={current === undefined || current === null ? "" : String(current)}
              onChange={(e) => setValue(key, e.target.value, numeric)}
            />
          </div>
        );
      })}
    </div>
  );
}
