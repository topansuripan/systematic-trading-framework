interface Props {
  label: string;
  value: string;
  // tone: "auto" colors by sign of numericValue; "pos"/"neg"/"none" force it.
  tone?: "auto" | "pos" | "neg" | "none";
  numericValue?: number | null;
}

export default function MetricCard({
  label,
  value,
  tone = "none",
  numericValue,
}: Props) {
  let cls = "value";
  if (tone === "pos") cls += " pos";
  else if (tone === "neg") cls += " neg";
  else if (tone === "auto" && numericValue != null && !Number.isNaN(numericValue)) {
    if (numericValue > 0) cls += " pos";
    else if (numericValue < 0) cls += " neg";
  }
  return (
    <div className="metric-card">
      <div className="label">{label}</div>
      <div className={cls}>{value}</div>
    </div>
  );
}
