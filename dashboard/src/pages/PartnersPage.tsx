import { api, type PartnerHealth } from "../api";
import { count, midnight, when } from "../format";
import { href } from "../router";
import { usePolling } from "../usePolling";

export function PartnersPage() {
  const { data, error } = usePolling("partners today", () => api.partners(midnight()), 5);
  return (
    <>
      <h1>Partners</h1>
      {error && <p className="reason">{error}</p>}
      {data?.length === 0 && (
        <p className="empty">No partners yet. Add a folder with a partner.yaml in mappings/partners.</p>
      )}
      <ul className="partners">
        {data?.map((partner) => (
          <PartnerCard key={partner.id} partner={partner} />
        ))}
      </ul>
    </>
  );
}

function PartnerCard({ partner }: { partner: PartnerHealth }) {
  const rate = partner.messages ? partner.rejected / partner.messages : 0;
  const stuck = partner.open_dead + partner.open_failed;
  return (
    <li>
      <h2>
        <a href={href("messages", { partner: partner.id })}>{partner.name}</a>
      </h2>
      <p className="account">
        SFTP account {partner.id}
        {!partner.active && ", not active"}
      </p>
      <dl>
        <dt>Last message</dt>
        <dd>{partner.last_message_at ? when(partner.last_message_at) : "None yet"}</dd>
        <dt>Today</dt>
        <dd>{count(partner.messages, "message")}</dd>
        <dt>Rejected today</dt>
        <dd>
          {partner.messages === 0
            ? "None"
            : `${partner.rejected.toLocaleString()} (${(rate * 100).toFixed(rate > 0 && rate < 0.1 ? 1 : 0)}%)`}
          <span className="share" aria-hidden="true">
            <span style={{ width: `${rate * 100}%` }} />
          </span>
        </dd>
        <dt>Undelivered</dt>
        <dd>{stuck ? <a href={href("undelivered")}>{count(stuck, "message")}</a> : "None"}</dd>
        <dt>Not confirmed</dt>
        <dd>
          {partner.unconfirmed ? (
            <a href={href("messages", { partner: partner.id, type: "ORDRSP" })}>
              {count(partner.unconfirmed, "message")} from us
            </a>
          ) : (
            "None"
          )}
        </dd>
      </dl>
    </li>
  );
}
