import { api } from "../api";
import { count, STATUSES, TYPES, typeName, when } from "../format";
import { StatusMark } from "../parts/StatusMark";
import { href, replaceRoute } from "../router";
import { usePolling } from "../usePolling";

const SIZE = 50;

/** From the filters in the address to the API's parameters. Days are days of this time zone. */
function toApi(query: URLSearchParams, page: number) {
  const found = new URLSearchParams({ limit: String(SIZE), offset: String(page * SIZE) });
  for (const name of ["number", "partner", "type", "status"]) {
    const value = query.get(name);
    if (value) found.set(name, value);
  }
  const from = query.get("from");
  const to = query.get("to");
  if (from) found.set("since", new Date(`${from}T00:00`).toISOString());
  if (to) {
    const end = new Date(`${to}T00:00`);
    end.setDate(end.getDate() + 1); // the last day counts as a whole
    found.set("until", end.toISOString());
  }
  return found;
}

export function MessagesPage({ query }: { query: URLSearchParams }) {
  const page = Math.max(0, Number(query.get("page")) || 0);
  const search = toApi(query, page);
  const { data, error } = usePolling(String(search), () => api.messages(search));
  const partners = usePolling("partners", () => api.partners(new Date()), 30);
  const filtered = [...query.keys()].some((name) => name !== "page");

  function change(name: string, value: string) {
    const next = new URLSearchParams(query);
    if (value) next.set(name, value);
    else next.delete(name);
    if (name !== "page") next.delete("page");
    replaceRoute(href("messages", next));
  }

  const input = (name: string) => ({
    value: query.get(name) ?? "",
    onChange: (event: { target: { value: string } }) => change(name, event.target.value),
  });

  const from = page * SIZE;

  return (
    <>
      <h1>Messages</h1>
      <form className="filters" role="search" onSubmit={(event) => event.preventDefault()}>
        <label className="wide">
          Document or order number
          <input type="search" {...input("number")} />
        </label>
        <label>
          Partner
          <select {...input("partner")}>
            <option value="">All</option>
            {partners.data?.map((partner) => (
              <option key={partner.id} value={partner.id}>
                {partner.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          Type
          <select {...input("type")}>
            <option value="">All</option>
            {Object.entries(TYPES).map(([code, name]) => (
              <option key={code} value={code}>
                {name}
              </option>
            ))}
          </select>
        </label>
        <label>
          Status
          <select {...input("status")}>
            <option value="">All</option>
            {Object.entries(STATUSES).map(([code, name]) => (
              <option key={code} value={code}>
                {name}
              </option>
            ))}
          </select>
        </label>
        <label>
          From
          <input type="date" {...input("from")} />
        </label>
        <label>
          To
          <input type="date" {...input("to")} />
        </label>
        {filtered && (
          <button type="button" className="quiet" onClick={() => replaceRoute(href("messages"))}>
            Clear filters
          </button>
        )}
      </form>

      {error && (
        <p className="reason" role="alert">
          {error}
        </p>
      )}
      {data && data.total === 0 && (
        <p className="empty">
          {filtered
            ? "No message fits these filters."
            : "No messages yet. Upload an .edi file to a partner's inbox, and it appears here."}
        </p>
      )}
      {data && data.total > 0 && (
        <>
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th>Received</th>
                  <th>Status</th>
                  <th>Number</th>
                  <th>Type</th>
                  <th>Partner</th>
                  <th>Order</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((message) => (
                  <tr key={message.id}>
                    <td>{when(message.created_at)}</td>
                    <td>
                      <StatusMark status={message.status} />
                    </td>
                    <td>
                      <a href={href(`messages/${message.id}`)}>
                        {message.document_number || "Without a number"}
                      </a>
                    </td>
                    <td>{typeName(message.message_type)}</td>
                    <td>{message.partner_id}</td>
                    <td>{message.order_number !== message.document_number && message.order_number}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="pages">
            <span role="status">
              {data.total > SIZE
                ? `${from + 1} to ${from + data.items.length} of ${count(data.total, "message")}`
                : count(data.total, "message")}
            </span>
            {page > 0 && (
              <button type="button" onClick={() => change("page", String(page - 1))}>
                Newer
              </button>
            )}
            {from + SIZE < data.total && (
              <button type="button" onClick={() => change("page", String(page + 1))}>
                Older
              </button>
            )}
          </div>
        </>
      )}
    </>
  );
}
