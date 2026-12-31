import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { api, setToken } from "../api";
import { ErrorNote } from "../components/ui";
import { LanguageSelect, useLocale } from "../i18n";

export function Login({ onDone }: { onDone: () => void }) {
  const { t } = useLocale();
  const [username, setUsername] = useState("admin");
  const [password, setPassword] = useState("");
  const signIn = useMutation({
    mutationFn: () => api<{ access_token: string }>("/auth/login", { method: "POST", json: { username, password } }),
    onSuccess: (r) => {
      setToken(r.access_token);
      onDone();
    },
  });
  return (
    <div className="login">
      <form onSubmit={(event) => { event.preventDefault(); signIn.mutate(); }}>
        <div className="login-head">
          <img src="/logo.svg" alt="" />
          <LanguageSelect />
        </div>
        <div>
          <h1>AssetForge</h1>
          <p className="muted">{t("Entre para criar e organizar modelos 3D.")}</p>
        </div>
        <label className="field">
          {t("Usuário")}
          <input value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" autoFocus />
        </label>
        <label className="field">
          {t("Senha")}
          <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" />
        </label>
        <ErrorNote error={signIn.error} />
        <button className="primary" disabled={signIn.isPending || !password} type="submit">{t("Entrar")}</button>
      </form>
    </div>
  );
}
