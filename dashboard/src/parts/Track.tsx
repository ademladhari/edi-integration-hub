import type { MessageDetail, Status } from "../api";
import { STATUSES, when } from "../format";
import { kindOf } from "./StatusMark";

const TO_THE_ERP: Status[] = ["RECEIVED", "VALIDATED", "MAPPED", "DELIVERED"];
const CONFIRMATION: Status[] = ["RECEIVED", "VALIDATED", "MATCHED"];
const TO_THE_PARTNER: Status[] = ["CREATED", "VALIDATED", "SENT", "ACKNOWLEDGED"];

type Exits = Partial<Record<Status, { after: Status; returns: boolean }>>;

/** Where a message leaves the usual route, after which stop, and whether it can come back. */
const EXITS: Exits = {
  DUPLICATE: { after: "RECEIVED", returns: false },
  REJECTED: { after: "RECEIVED", returns: false },
  FAILED: { after: "VALIDATED", returns: true },
  DEAD: { after: "MAPPED", returns: true },
};
const OUTBOUND_EXITS: Exits = {
  FAILED: { after: "CREATED", returns: true },
  REJECTED: { after: "SENT", returns: true },
};

function routeOf(message: MessageDetail) {
  if (message.direction === "out") return TO_THE_PARTNER;
  return message.message_type === "CONTRL" ? CONFIRMATION : TO_THE_ERP;
}

/** The way of a message through the hub, and where it is now. */
export function Track({ message }: { message: MessageDetail }) {
  const { status, events } = message;
  const route = routeOf(message);
  const exit = (message.direction === "out" ? OUTBOUND_EXITS : EXITS)[status];
  // A message can fail at two places, so ask its history where it left the route.
  const left = events.findLast((event) => event.to_status === status)?.from_status;
  const last = route.indexOf(exit ? (left ?? exit.after) : status);
  const stops = route.slice(0, last + 1);
  if (exit) stops.push(status);
  const ahead = exit && !exit.returns ? [] : route.slice(last + 1);

  const reached = (stop: Status) => events.findLast((event) => event.to_status === stop)?.at;

  return (
    <ol className="track" aria-label="Way through the hub">
      {stops.map((stop) => {
        const at = reached(stop);
        return (
          <li
            key={stop}
            className={stop === status ? `now ${kindOf(stop)}` : "done"}
            aria-current={stop === status ? "step" : undefined}
          >
            <span>{STATUSES[stop]}</span>
            {at && <time dateTime={at}>{when(at)}</time>}
          </li>
        );
      })}
      {ahead.map((stop) => (
        <li key={stop} className="ahead">
          <span>{STATUSES[stop]}</span>
        </li>
      ))}
    </ol>
  );
}
