import { store } from "/plugins/token_tracking/webui/token-tracking-store.js";

export default function refresh(eventType, envelope) {
  if (eventType !== "token_tracking_changed") return;
  const revision = Number(envelope?.data?.revision || 0);
  if (Number.isFinite(revision)) store.scheduleRefresh(revision);
}
