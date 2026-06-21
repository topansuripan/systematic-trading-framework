import { useMemo, useState } from "react";
import type { TradeRow } from "../lib/api";

const PAGE_SIZE = 25;

// Format a numeric-looking cell to a tidy fixed precision; pass through others.
function fmtCell(key: string, value: string): string {
  const n = Number(value);
  if (value === "" || Number.isNaN(n)) return value;
  if (key.includes("time")) return value;
  if (key.includes("pct")) return n.toFixed(2);
  if (key.includes("price")) return n.toFixed(2);
  if (Math.abs(n) >= 1) return n.toFixed(2);
  return n.toFixed(6);
}

function signClass(key: string, value: string): string {
  if (!(key === "pnl" || key === "pnl_pct")) return "";
  const n = Number(value);
  if (Number.isNaN(n)) return "";
  return n > 0 ? "pos" : n < 0 ? "neg" : "";
}

export default function TradesTable({ trades }: { trades: TradeRow[] }) {
  const [page, setPage] = useState(0);

  const columns = useMemo(
    () => (trades.length ? Object.keys(trades[0]) : []),
    [trades]
  );
  const pageCount = Math.max(1, Math.ceil(trades.length / PAGE_SIZE));
  const safePage = Math.min(page, pageCount - 1);
  const slice = trades.slice(
    safePage * PAGE_SIZE,
    safePage * PAGE_SIZE + PAGE_SIZE
  );

  if (!trades.length) {
    return <p className="muted">No trades recorded for this report.</p>;
  }

  return (
    <div>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              {columns.map((c) => (
                <th key={c}>{c}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {slice.map((row, i) => (
              <tr key={safePage * PAGE_SIZE + i}>
                {columns.map((c) => (
                  <td key={c} className={signClass(c, row[c] ?? "")}>
                    <span className={"value " + signClass(c, row[c] ?? "")}>
                      {fmtCell(c, row[c] ?? "")}
                    </span>
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="pagination">
        <button
          className="ghost"
          disabled={safePage <= 0}
          onClick={() => setPage(safePage - 1)}
        >
          ‹ Prev
        </button>
        <span className="muted">
          Page {safePage + 1} / {pageCount} · {trades.length} trades
        </span>
        <button
          className="ghost"
          disabled={safePage >= pageCount - 1}
          onClick={() => setPage(safePage + 1)}
        >
          Next ›
        </button>
      </div>
    </div>
  );
}
