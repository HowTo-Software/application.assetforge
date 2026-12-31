import { Component, type ReactNode } from "react";
import { useLocale } from "../i18n";
import { record } from "../trace";

function Broken({ error, onRetry }: { error: Error; onRetry: () => void }) {
  const { t } = useLocale();
  return (
    <div className="empty" role="alert">
      <h2>{t("Esta página parou de funcionar")}</h2>
      <p>{t("O resto do AssetForge continua funcionando. O erro foi registrado em Diagnóstico.")}</p>
      <p className="mono">{error.message}</p>
      <button onClick={onRetry}>{t("Tentar de novo")}</button>
    </div>
  );
}

/** Keeps the menu usable when a page breaks. Give it the path as ``key`` so another page starts clean. */
export class ErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state: { error: Error | null } = { error: null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  componentDidCatch(error: Error) {
    record({ method: "page", path: location.pathname, status: 0, ms: 0, requestId: "", error: `${error.name}: ${error.message}` });
  }

  render() {
    return this.state.error ? <Broken error={this.state.error} onRetry={() => this.setState({ error: null })} /> : this.props.children;
  }
}
