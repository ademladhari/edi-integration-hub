import { api } from "../api";
import { when } from "../format";
import { usePolling } from "../usePolling";

export function AlertBanner() {
  const { data } = usePolling("alerts", api.alerts, 10);
  if (!data) return null;
  if (!data.reachable) {
    return (
      <p className="alerts unknown" role="status">
        Alertmanager doesn't answer, so alerts can't be shown.
      </p>
    );
  }
  if (data.alerts.length === 0) return null;
  return (
    <ul className="alerts" role="alert">
      {data.alerts.map((alert) => (
        <li key={`${alert.name} ${alert.summary}`}>
          <strong>{alert.name}</strong> {alert.summary}{" "}
          <span className="since">since {when(alert.since)}</span>{" "}
          {alert.runbook_url && (
            <a href={alert.runbook_url} target="_blank" rel="noreferrer">
              What to do
            </a>
          )}
        </li>
      ))}
    </ul>
  );
}
