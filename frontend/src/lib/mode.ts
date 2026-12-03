/** Mail-only build (one office's mail desk, e.g. the CoE): `VITE_MAIL_ONLY=1 npm run build`.
 * Only the Mail Desk and Mail Records exist; no chat, documents or demo accounts. */
export const MAIL_ONLY = import.meta.env.VITE_MAIL_ONLY === "1";
