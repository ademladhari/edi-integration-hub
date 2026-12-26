import { Fragment, useState } from "react";

import type { Content, Issue, Segment, Value } from "../api";

/** The original message. Point at a value for its official name, or open a line to see them all. */
export function RawFile({ content, issues }: { content: Content; issues: Issue[] }) {
  const [open, setOpen] = useState<number>();
  if (content.text !== null) return <PlainText text={content.text} issues={issues} />;

  return (
    <ol className="raw">
      {content.segments.map((segment) => {
        const own = issues.filter((issue) => issue.segment === segment.number);
        const worst = own.some((issue) => issue.severity === "error") ? "error" : "warning";
        const isOpen = open === segment.number;
        return (
          <li key={segment.number} id={`segment-${segment.number}`} className={own.length ? worst : ""}>
            <button
              type="button"
              className="number"
              aria-expanded={isOpen}
              aria-label={`Segment ${segment.number}, ${segment.tag} ${segment.name}`}
              onClick={() => setOpen(isOpen ? undefined : segment.number)}
            >
              {segment.number}
            </button>
            <div>
              <code>
                <b title={segment.name}>{segment.tag}</b>
                <Elements segment={segment} content={content} issues={own} />
                {content.terminator}
              </code>
              {own.map((issue) => (
                <p key={`${issue.code} ${issue.element} ${issue.component}`} className="reason">
                  {issue.message}
                </p>
              ))}
              {isOpen && <Names segment={segment} />}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

function Elements({
  segment,
  content,
  issues,
}: {
  segment: Segment;
  content: Content;
  issues: Issue[];
}) {
  return segment.elements.map((element, e) => (
    <Fragment key={e}>
      <i>{content.element_separator}</i>
      {element.map((value, c) => {
        const wrong = issues.some(
          (issue) => issue.element === e + 1 && (issue.component ?? c + 1) === c + 1,
        );
        return (
          <Fragment key={c}>
            {c > 0 && <i>{content.component_separator}</i>}
            <ValueText value={value} wrong={wrong} />
          </Fragment>
        );
      })}
    </Fragment>
  ));
}

function ValueText({ value, wrong }: { value: Value; wrong: boolean }) {
  if (!value.raw && !wrong) return null;
  return (
    <span className={wrong ? "value wrong" : "value"}>
      {value.raw || "\u2423"}
      <span className="tip" role="tooltip">
        {value.name} <small>{value.ref}</small>
        {value.meaning && <em>{value.meaning}</em>}
      </span>
    </span>
  );
}

function Names({ segment }: { segment: Segment }) {
  return (
    <dl className="names">
      <dt>{segment.tag}</dt>
      <dd>{segment.name}</dd>
      {segment.elements.flat().map(
        (value, i) =>
          value.raw && (
            <Fragment key={i}>
              <dt>{value.name}</dt>
              <dd>
                {value.raw}
                {value.meaning && ` (${value.meaning})`}
              </dd>
            </Fragment>
          ),
      )}
    </dl>
  );
}

/** A file that can't be split into segments, with the place where reading it stopped. */
function PlainText({ text, issues }: { text: string; issues: Issue[] }) {
  const [issue] = issues;
  const start = Math.min(issue?.offset ?? text.length, text.length);
  const end = text.indexOf("'", start) + 1 || Math.min(start + 40, text.length);
  return (
    <>
      {issue && <p className="reason">{issue.message}</p>}
      <pre className="raw">
        {text.slice(0, start)}
        {issue && <mark>{text.slice(start, end) || "\u2423"}</mark>}
        {text.slice(end)}
      </pre>
    </>
  );
}
