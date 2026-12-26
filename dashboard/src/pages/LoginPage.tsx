import { type FormEvent, useState } from "react";

import { api, ApiError } from "../api";

export function LoginPage({ onLogin }: { onLogin: (name: string) => void }) {
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    try {
      const me = await api.login(String(form.get("username")), String(form.get("password")));
      onLogin(me.name);
    } catch (problem) {
      const wrong = problem instanceof ApiError && problem.status === 401;
      setError(wrong ? "The username or the password is wrong." : String((problem as Error).message));
      setBusy(false);
    }
  }

  return (
    <main className="login">
      <form onSubmit={submit}>
        <h1>EDI hub</h1>
        <label>
          Username
          <input name="username" autoComplete="username" defaultValue="admin" required />
        </label>
        <label>
          Password
          <input name="password" type="password" autoComplete="current-password" required autoFocus />
        </label>
        {error && (
          <p className="reason" role="alert">
            {error}
          </p>
        )}
        <button type="submit" disabled={busy}>
          Log in
        </button>
        <p className="hint">
          The password is <code>DASHBOARD_PASSWORD</code> in the file <code>.env</code>.
        </p>
      </form>
    </main>
  );
}
