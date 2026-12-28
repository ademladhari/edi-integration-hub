import { useState } from "react";

import { api, type MessageDetail, type Outcome } from "../api";
import { count, STATUSES, typeName, when } from "../format";
import { RawFile } from "../parts/RawFile";
import { Track } from "../parts/Track";
import { href } from "../router";
import { usePolling } from "../usePolling";

const FINAL = ["DELIVERED", "REJECTED", "DUPLICATE", "MATCHED", "ACKNOWLEDGED"];

export function MessagePage({ id }: { id: string }) {
  const [slow, setSlow] = useState(false);
  const { data: message, error, reload } = usePolling(
    id,
    async () => {
      const found = await api.message(id);
      setSlow(FINAL.includes(found.status)); // nothing changes any more
      return found;
    },
    slow ? 30 : 2,
  );
  // A message from us gets its file a little later, and perhaps a new one after a correction.
  const version = message && `${message.file.control_reference} ${message.file.size}`;
  const content = usePolling(`content ${id} ${version}`, () => api.content(id), 3600);

  if (!message) return error ? <p className="reason">{error}</p> : null;
  const errors = message.issues.filter((issue) => issue.severity === "error");
  const ours = message.direction === "out";

  return (
    <>
      <p className="back">
        <a href={href("messages")}>All messages</a>
      </p>
      <h1>
        {typeName(message.message_type)} {message.document_number}
      </h1>
      <p className="facts">
        {ours ? "To" : "From"}{" "}
        <a href={href("messages", { partner: message.partner_id })}>{message.partner_id}</a>, in the file{" "}
        {message.file.source_name}
        {message.order_number && message.order_number !== message.document_number && (
          <>
            , for order{" "}
            <a href={href("messages", { number: message.order_number })}>{message.order_number}</a>
          </>
        )}
      </p>
      {message.related.length > 0 && (
        <p className="facts">
          Belongs to{" "}
          {message.related.map((other, i) => (
            <span key={other.id}>
              {i > 0 && ", "}
              <a href={href(`messages/${other.id}`)}>
                {typeName(other.message_type)} {other.document_number}
              </a>{" "}
              ({STATUSES[other.status].toLowerCase()})
            </span>
          ))}
        </p>
      )}
      <Track message={message} />
      <Situation message={message} onChange={reload} />

      <div className="side-by-side">
        <section aria-labelledby="original">
          <h2 id="original">{ours ? "What the partner gets" : "What the partner sent"}</h2>
          {errors.length > 1 && (
            <ul className="jump">
              {errors.map((issue, i) => (
                <li key={i}>
                  <button
                    type="button"
                    className="link"
                    onClick={() =>
                      document
                        .getElementById(`segment-${issue.segment}`)
                        ?.scrollIntoView({ block: "center" })
                    }
                  >
                    Segment {issue.segment}
                  </button>{" "}
                  {issue.message}
                </li>
              ))}
            </ul>
          )}
          {content.data && <RawFile content={content.data} issues={message.issues} />}
          {content.error && <p className="reason">{content.error}</p>}
          {message.file.size > 0 && (
            <p>
              <a href={`/api/messages/${id}/file`}>Download the file</a>
            </p>
          )}
        </section>
        <section aria-labelledby="json">
          <h2 id="json">{ours ? "What the ERP answered" : "What the ERP gets"}</h2>
          {message.document ? (
            <pre className="json">{JSON.stringify(message.document, null, 2)}</pre>
          ) : (
            <p className="empty">Nothing. {noDocument(message)}</p>
          )}
        </section>
      </div>

      <div className="side-by-side">
        <section aria-labelledby="history">
          <h2 id="history">History</h2>
          <ol className="history">
            {message.events.map((event, i) => (
              <li key={i}>
                <time dateTime={event.at}>{when(event.at)}</time>
                <span>
                  {STATUSES[event.to_status]}
                  {typeof event.detail.by === "string"
                    ? `, by ${event.detail.by}`
                    : `, by the ${event.service} service`}
                </span>
              </li>
            ))}
          </ol>
          {message.attempts.length > 0 && (
            <>
              <h3>{count(message.attempts.length, "delivery attempt")}</h3>
              <ol className="history attempts">
                {message.attempts.map((attempt, i) => (
                  <li key={i}>
                    <time dateTime={attempt.at}>{when(attempt.at)}</time>
                    <span>
                      {attempt.status_code ?? "No answer"} after {attempt.duration_ms} ms
                      {attempt.error && <small>{attempt.error}</small>}
                    </span>
                  </li>
                ))}
              </ol>
            </>
          )}
        </section>
        <section aria-labelledby="answer" hidden={ours || message.message_type === "CONTRL"}>
          <h2 id="answer">Our answer to the partner</h2>
          {message.acknowledgement ? (
            <>
              <p>
                {message.acknowledgement.accepted ? "The file was accepted." : "Errors were reported."}{" "}
                {message.acknowledgement.sent_at
                  ? `Sent ${when(message.acknowledgement.sent_at)} as ${message.acknowledgement.file_name}.`
                  : "Not sent yet."}
              </p>
              <pre className="raw">{message.acknowledgement.content.replaceAll("'", "'\n").trim()}</pre>
            </>
          ) : (
            <p className="empty">
              {message.status === "REJECTED"
                ? "None. The file doesn't say who sent it, so nobody can be answered."
                : "None yet."}
            </p>
          )}
        </section>
      </div>
    </>
  );
}

function noDocument(message: MessageDetail) {
  if (message.message_type === "CONTRL") return "It only says whether the partner took our message.";
  switch (message.status) {
    case "REJECTED":
      return "The message has errors, so it goes no further.";
    case "DUPLICATE":
      return "The original was processed, this copy wasn't.";
    case "FAILED":
      return wasNeverChecked(message)
        ? "The message wasn't checked yet."
        : "The mapping couldn't fill every field.";
    default:
      return "The message isn't mapped yet.";
  }
}

/** It failed right after it came in, because the partner's rules can't be read. */
const wasNeverChecked = (message: MessageDetail) => message.events.at(-1)?.from_status === "RECEIVED";

/** What there is to say about a message of ours, and what can be done about it. */
function OurSituation({ message, onChange }: { message: MessageDetail; onChange: () => void }) {
  const { error, reasons } = message.events.at(-1)?.detail ?? {};
  switch (message.status) {
    case "SENT":
      return (
        <div className="situation">
          <p>In the partner's outbox. They haven't confirmed it yet.</p>
          <ActionButton label="Send again" run={() => api.resend([message.id])} onDone={onChange} />
        </div>
      );
    case "REJECTED":
      return (
        <div className="situation bad">
          <p>
            The partner refused this message. Correct our template for them, then reprocess.{" "}
            {Array.isArray(reasons) && reasons.length > 0 && <code>{reasons.join(", ")}</code>}
          </p>
          <ActionButton label="Reprocess" run={() => api.reprocess([message.id])} onDone={onChange} />
        </div>
      );
    case "FAILED":
      return (
        <div className="situation bad">
          <p>
            We couldn't make a valid file, so nothing was sent. Correct our template for this partner, then
            reprocess. {typeof error === "string" && <code>{error}</code>}
          </p>
          <ActionButton label="Reprocess" run={() => api.reprocess([message.id])} onDone={onChange} />
        </div>
      );
    default:
      return null;
  }
}

/** Why a message stopped, and what can be done about it. */
function Situation({ message, onChange }: { message: MessageDetail; onChange: () => void }) {
  const reason = message.events.at(-1)?.detail.error;

  if (message.direction === "out") return <OurSituation message={message} onChange={onChange} />;
  if (message.status === "DUPLICATE") {
    return (
      <p className="situation">
        The partner sent this file before, so it wasn't processed again.{" "}
        {message.duplicate_of && <a href={href(`messages/${message.duplicate_of}`)}>Open the original</a>}
      </p>
    );
  }
  if (message.status === "DEAD") {
    return (
      <div className="situation bad">
        <p>The ERP didn't take this message. {typeof reason === "string" && <code>{reason}</code>}</p>
        <ActionButton label="Resend" run={() => api.resend([message.id])} onDone={onChange} />
      </div>
    );
  }
  if (message.status === "FAILED") {
    return (
      <div className="situation bad">
        <p>
          {wasNeverChecked(message)
            ? "Our rules for this partner have a mistake, so the file wasn't checked. Correct rules.yaml, then reprocess."
            : "Our mapping doesn't fit this message. Correct the mapping file, then reprocess."}{" "}
          {typeof reason === "string" && <code>{reason}</code>}
        </p>
        <ActionButton label="Reprocess" run={() => api.reprocess([message.id])} onDone={onChange} />
      </div>
    );
  }
  return null;
}

function ActionButton({
  label,
  run,
  onDone,
}: {
  label: string;
  run: () => Promise<Outcome>;
  onDone: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string>();

  async function click() {
    setBusy(true);
    try {
      const outcome = await run();
      setProblem(outcome.skipped[0] && `Nothing changed: ${outcome.skipped[0].reason}.`);
      onDone();
    } catch (error) {
      setProblem((error as Error).message);
    }
    setBusy(false);
  }

  return (
    <>
      <button type="button" onClick={click} disabled={busy}>
        {label}
      </button>
      {problem && <p role="alert">{problem}</p>}
    </>
  );
}
