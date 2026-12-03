import { Navigate } from "react-router-dom";
import { useAuth } from "../lib/auth";

/** Mail-only build: the start page is the Mail Desk (or sign-in). */
export default function MailHome() {
  const { me, ready } = useAuth();
  if (!ready) return null;
  return <Navigate to={me.role === "staff" || me.role === "admin" ? "/mail" : "/login"} replace />;
}
