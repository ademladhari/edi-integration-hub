import type { HistoryEvent, Status } from "../api";
import { STATUSES, when } from "../format";
import { kindOf } from "./StatusMark";

const ROUTE: Status[] = ["RECEIVED", "VALIDATED", "MAPPED", "DELIVERED"];

/** Where a message leaves the usual route, after which stop, and whether it can come back. */
const EXITS: Partial<Record<Status, { after: Status; returns: boolean }>> = {
  DUPLICATE: { after: "RECEIVED", returns: false },
  REJECTED: { after: "RECEIVED", returns: false },
  FAILED: { after: "VALIDATED", returns: true },
  DEAD: { after: "MAPPED", returns: true },
};

/** The way of a message through the hub, and where it is now. */
export function Track({ status, events }: { status: Status; events: HistoryEvent[] }) {
  const exit = EXITS[status];
  // A message can fail at two places, so ask its history where it left the route.
  const left = events.findLast((event) => event.to_status === status)?.from_status;
  const last = ROUTE.indexOf(exit ? (left ?? exit.after) : status);
  const stops = ROUTE.slice(0, last + 1);
  if (exit) stops.push(status);
  const ahead = exit && !exit.returns ? [] : ROUTE.slice(last + 1);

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
