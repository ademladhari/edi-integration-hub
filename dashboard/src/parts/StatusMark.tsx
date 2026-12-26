import type { Status } from "../api";
import { STATUSES } from "../format";

/** The status as a word with a shape, so it can be told apart without seeing colours. */
export function StatusMark({ status }: { status: Status }) {
  return <span className={`status ${kindOf(status)}`}>{STATUSES[status]}</span>;
}

export function kindOf(status: Status) {
  if (status === "DELIVERED" || status === "ACKNOWLEDGED") return "good";
  if (status === "REJECTED" || status === "DEAD" || status === "FAILED") return "bad";
  return status === "DUPLICATE" || status === "MATCHED" ? "aside" : "moving";
}
