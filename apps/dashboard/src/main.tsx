import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { ApiError } from "./api";
import { App } from "./App";
import { DialogProvider } from "./components/dialogs";
import { LocaleProvider } from "./i18n";
import "./styles/index.css";
import { applyStoredTheme } from "./theme";
import { watchPageErrors } from "./trace";

applyStoredTheme();
watchPageErrors();

const qc = new QueryClient({
  defaultOptions: {
    queries: {
      // a refusal (401, 404, 422…) will not change by asking again
      retry: (failures, error) => failures < 1 && !(error instanceof ApiError && error.status >= 400 && error.status < 500),
      refetchOnWindowFocus: false,
      staleTime: 2000,
    },
  },
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={qc}>
      <BrowserRouter>
        <LocaleProvider><DialogProvider><App /></DialogProvider></LocaleProvider>
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
