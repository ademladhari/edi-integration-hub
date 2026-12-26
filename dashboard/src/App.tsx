import { useEffect, useState } from "react";

import { api, session } from "./api";
import { count } from "./format";
import { MessagePage } from "./pages/MessagePage";
import { MessagesPage } from "./pages/MessagesPage";
import { LoginPage } from "./pages/LoginPage";
import { PartnersPage } from "./pages/PartnersPage";
import { UndeliveredPage } from "./pages/UndeliveredPage";
import { AlertBanner } from "./parts/AlertBanner";
import { href, useRoute } from "./router";
import { usePolling } from "./usePolling";

export function App() {
  const [user, setUser] = useState<string | null>();

  useEffect(() => {
    session.onEnd = () => setUser(null);
    api.me().then(
      (me) => setUser(me.name),
      () => setUser(null),
    );
  }, []);

  if (user === undefined) return null;
  if (user === null) return <LoginPage onLogin={setUser} />;
  return <Dashboard onLogout={() => api.logout().finally(() => setUser(null))} />;
}

function Dashboard({ onLogout }: { onLogout: () => void }) {
  const { parts, query } = useRoute();
  const [page = "messages", id] = parts;
  const stuck = usePolling(
    "stuck",
    () => api.messages(new URLSearchParams("status=DEAD&status=FAILED&limit=1")),
    5,
  );
  const waiting = stuck.data?.total ?? 0;

  const link = (target: string, text: React.ReactNode) => (
    <a href={href(target)} aria-current={page === target ? "page" : undefined}>
      {text}
    </a>
  );

  return (
    <>
      <header className="top">
        <strong className="brand">EDI hub</strong>
        <nav aria-label="Pages">
          {link("messages", "Messages")}
          {link(
            "undelivered",
            <>
              Undelivered
              {waiting > 0 && (
                <span className="count" aria-label={count(waiting, "message")}>
                  {waiting}
                </span>
              )}
            </>,
          )}
          {link("partners", "Partners")}
        </nav>
        <button type="button" className="quiet" onClick={onLogout}>
          Log out
        </button>
      </header>
      <AlertBanner />
      <main>
        {page === "messages" && id && <MessagePage key={id} id={id} />}
        {page === "messages" && !id && <MessagesPage query={query} />}
        {page === "undelivered" && <UndeliveredPage />}
        {page === "partners" && <PartnersPage />}
        {!["messages", "undelivered", "partners"].includes(page) && (
          <p>
            There is no page here. Go to <a href={href("messages")}>Messages</a>.
          </p>
        )}
      </main>
    </>
  );
}
