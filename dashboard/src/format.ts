import type { Status } from "./api";

export const STATUSES: Record<Status, string> = {
  RECEIVED: "Received",
  VALIDATED: "Validated",
  MAPPED: "Mapped",
  DELIVERED: "Delivered",
  REJECTED: "Rejected",
  DUPLICATE: "Duplicate",
  FAILED: "Failed",
  DEAD: "Dead",
  MATCHED: "Matched",
  CREATED: "Created",
  SENT: "Sent",
  ACKNOWLEDGED: "Confirmed",
};

export const TYPES: Record<string, string> = {
  ORDERS: "Order",
  DESADV: "Despatch advice",
  INVOIC: "Invoice",
  ORDRSP: "Order response",
  CONTRL: "Confirmation",
};

/** The kind of message in words, or its code if we have no word for it. */
export const typeName = (type: string) => TYPES[type] ?? (type || "Unknown message");

const time = new Intl.DateTimeFormat(undefined, { timeStyle: "medium" });
const dayAndTime = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "medium" });

export function midnight() {
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  return today;
}

/** The time alone for today, with the date for any other day. */
export function when(iso: string) {
  const date = new Date(iso);
  return date >= midnight() ? time.format(date) : dayAndTime.format(date);
}

export const count = (n: number, one: string, many = `${one}s`) =>
  `${n.toLocaleString()} ${n === 1 ? one : many}`;
