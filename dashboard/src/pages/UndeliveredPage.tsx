import { useState } from "react";

import { api, type Outcome, type Page } from "../api";
import { count, typeName, when } from "../format";
import { href } from "../router";
import { usePolling } from "../usePolling";

const LIMIT = 500;

export function UndeliveredPage() {
  return (
    <>
      <h1>Undelivered</h1>
      <Stuck
        status="DEAD"
        title="Not taken by the ERP"
        help="The hub tried several times, or the ERP refused the document. Resend once the ERP is well again."
        action="Resend"
        done="resent"
        run={api.resend}
        empty="Nothing here. Every message reached the ERP, or is on its way."
      />
      <Stuck
        status="FAILED"
        title="Not mapped"
        help="Something in our own files for the partner is wrong, for example an item is missing in products.csv. Open a message to see what. Correct it, then reprocess."
        action="Reprocess"
        done="reprocessed"
        run={api.reprocess}
        empty="Nothing here. Every accepted message could be mapped."
      />
      <Stuck
        status="REJECTED"
        direction="out"
        title="Refused by the partner"
        help="The partner's system didn't accept our message. Open it to see why. Correct our template for them, then reprocess."
        action="Reprocess"
        done="reprocessed"
        run={api.reprocess}
        empty="Nothing here. No partner has refused a message from us."
      />
    </>
  );
}

function Stuck(props: {
  status: "DEAD" | "FAILED" | "REJECTED";
  /** Only messages from us. */
  direction?: "out";
  title: string;
  help: string;
  action: string;
  done: string;
  run: (ids: string[]) => Promise<Outcome>;
  empty: string;
}) {
  const { status, title, action } = props;
  const query = new URLSearchParams({ status, limit: String(LIMIT) });
  if (props.direction) query.set("direction", props.direction);
  const { data, error, reload } = usePolling<Page>(status, () => api.messages(query));
  const [marked, setMarked] = useState<ReadonlySet<string>>(new Set());
  const [note, setNote] = useState<string>();
  const [busy, setBusy] = useState(false);

  const items = data?.items ?? [];
  // A message may have left the list since it was marked.
  const chosen = items.filter((item) => marked.has(item.id)).map((item) => item.id);
  const all = items.length > 0 && chosen.length === items.length;

  function toggle(id: string) {
    const next = new Set(marked);
    if (!next.delete(id)) next.add(id);
    setMarked(next);
  }

  async function act() {
    setBusy(true);
    try {
      const { done, skipped } = await props.run(chosen);
      const left = skipped.length ? `, ${count(skipped.length, "message")} had changed meanwhile` : "";
      setNote(`${count(done.length, "message")} ${props.done}${left}.`);
      setMarked(new Set());
      reload();
    } catch (problem) {
      setNote((problem as Error).message);
    }
    setBusy(false);
  }

  return (
    <section aria-labelledby={status} className="stuck">
      <h2 id={status}>{title}</h2>
      {error && <p className="reason">{error}</p>}
      {data && items.length === 0 && <p className="empty">{props.empty}</p>}
      {items.length > 0 && (
        <>
          <p className="help">{props.help}</p>
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th className="check">
                    <input
                      type="checkbox"
                      aria-label="Select all"
                      checked={all}
                      onChange={() => setMarked(new Set(all ? [] : items.map((item) => item.id)))}
                    />
                  </th>
                  <th>Since</th>
                  <th>Partner</th>
                  <th>Type</th>
                  <th>Number</th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => (
                  <tr key={item.id} className={marked.has(item.id) ? "marked" : ""}>
                    <td className="check">
                      <input
                        type="checkbox"
                        aria-label={`Select ${item.document_number}`}
                        checked={marked.has(item.id)}
                        onChange={() => toggle(item.id)}
                      />
                    </td>
                    <td>{when(item.updated_at)}</td>
                    <td>{item.partner_id}</td>
                    <td>{typeName(item.message_type)}</td>
                    <td>
                      <a href={href(`messages/${item.id}`)}>{item.document_number || "Without a number"}</a>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="pages">
            <button type="button" onClick={act} disabled={busy || chosen.length === 0}>
              {chosen.length ? `${action} ${count(chosen.length, "message")}` : action}
            </button>
            {data && data.total > items.length && (
              <span>
                The newest {items.length} of {data.total.toLocaleString()}
              </span>
            )}
          </div>
        </>
      )}
      <p role="status" className="note">
        {note}
      </p>
    </section>
  );
}
