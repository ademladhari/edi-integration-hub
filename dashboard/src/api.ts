// The API as the dashboard sees it. The same types are described at /docs.

export type Status =
  | "RECEIVED"
  | "DUPLICATE"
  | "REJECTED"
  | "VALIDATED"
  | "FAILED"
  | "MAPPED"
  | "DELIVERED"
  | "DEAD"
  | "MATCHED"
  | "CREATED"
  | "SENT"
  | "ACKNOWLEDGED";

export interface MessageSummary {
  id: string;
  partner_id: string;
  /** "in" comes from the partner, "out" from us. */
  direction: "in" | "out";
  message_type: string;
  document_number: string;
  order_number: string;
  status: Status;
  created_at: string;
  updated_at: string;
}

export interface Page {
  items: MessageSummary[];
  total: number;
}

export interface Issue {
  code: string;
  message: string;
  severity: "error" | "warning";
  tag: string | null;
  segment: number;
  line: number;
  offset: number;
  element: number | null;
  component: number | null;
}

export interface HistoryEvent {
  at: string;
  from_status: Status | null;
  to_status: Status;
  service: string;
  detail: Record<string, unknown>;
}

export interface Attempt {
  at: string;
  duration_ms: number;
  status_code: number | null;
  error: string | null;
}

export interface MessageDetail extends MessageSummary {
  reference: string;
  position: number;
  issues: Issue[];
  document: unknown;
  file: {
    source_name: string;
    control_reference: string;
    size: number;
    received_at: string;
  };
  events: HistoryEvent[];
  attempts: Attempt[];
  acknowledgement: {
    accepted: boolean;
    file_name: string;
    content: string;
    sent_at: string | null;
  } | null;
  duplicate_of: string | null;
  /** What it answers, and what answers it. */
  related: { id: string; message_type: string; document_number: string; status: Status }[];
}

export interface Value {
  ref: string;
  name: string;
  raw: string;
  meaning: string;
}

export interface Segment {
  number: number;
  line: number;
  tag: string;
  name: string;
  elements: Value[][];
}

export interface Content {
  segments: Segment[];
  text: string | null;
  component_separator: string;
  element_separator: string;
  terminator: string;
}

export interface PartnerHealth {
  id: string;
  name: string;
  active: boolean;
  last_message_at: string | null;
  messages: number;
  rejected: number;
  open_failed: number;
  open_dead: number;
  unconfirmed: number;
}

export interface Alerts {
  reachable: boolean;
  alerts: {
    name: string;
    severity: string;
    summary: string;
    runbook_url: string | null;
    since: string;
  }[];
}

export interface Outcome {
  done: string[];
  skipped: { id: string; reason: string }[];
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

/** Called when a session ends, so that the login page comes back wherever you are. */
export const session = { onEnd: () => {} };

async function call<T>(path: string, options?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, options);
  } catch {
    throw new ApiError(0, "The hub doesn't answer. Check that it is running: make status");
  }
  if (response.status === 401 && path !== "/login") session.onEnd();
  if (!response.ok) {
    const body: unknown = await response.json().catch(() => null);
    const detail = body && typeof body === "object" && "detail" in body ? body.detail : null;
    throw new ApiError(
      response.status,
      typeof detail === "string" ? detail : `The hub answered with error ${response.status}.`,
    );
  }
  return (response.status === 204 ? undefined : await response.json()) as T;
}

const post = <T>(path: string, body: unknown = {}) =>
  call<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });

export const api = {
  me: () => call<{ name: string }>("/me"),
  login: (username: string, password: string) => post<{ name: string }>("/login", { username, password }),
  logout: () => post<void>("/logout"),
  messages: (query: URLSearchParams) => call<Page>(`/messages?${query}`),
  message: (id: string) => call<MessageDetail>(`/messages/${id}`),
  content: (id: string) => call<Content>(`/messages/${id}/content`),
  partners: (since: Date) =>
    call<PartnerHealth[]>(`/partners?${new URLSearchParams({ since: since.toISOString() })}`),
  alerts: () => call<Alerts>("/alerts"),
  resend: (ids: string[]) => post<Outcome>("/messages/resend", { ids }),
  reprocess: (ids: string[]) => post<Outcome>("/messages/reprocess", { ids }),
};
