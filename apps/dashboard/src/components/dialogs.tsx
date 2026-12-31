import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useLocale } from "../i18n";

interface Question {
  title: string;
  text?: string;
  /** Label of the button that goes ahead. */
  action: string;
  danger?: boolean;
}
interface TextQuestion extends Question {
  label: string;
  value?: string;
  type?: "text" | "number";
  /** The button works with an empty answer too. */
  optional?: boolean;
}
interface Dialogs {
  confirm: (question: Question) => Promise<boolean>;
  /** null = cancelled. */
  prompt: (question: TextQuestion) => Promise<string | null>;
  toast: (message: string) => void;
}

const DialogContext = createContext<Dialogs | null>(null);

export function useDialogs(): Dialogs {
  const dialogs = useContext(DialogContext);
  if (!dialogs) throw new Error("DialogProvider is missing");
  return dialogs;
}

type Open = { question: Question & Partial<TextQuestion>; answer: (value: string | null) => void };

export function DialogProvider({ children }: { children: ReactNode }) {
  const { t } = useLocale();
  const ref = useRef<HTMLDialogElement>(null);
  const [open, setOpen] = useState<Open | null>(null);
  const [value, setValue] = useState("");
  const [message, setMessage] = useState("");

  const ask = useCallback((question: Open["question"]) => new Promise<string | null>((answer) => {
    setValue(question.value ?? "");
    setOpen({ question, answer });
  }), []);
  const dialogs = useMemo<Dialogs>(() => ({
    confirm: async (question) => (await ask(question)) !== null,
    prompt: ask,
    toast: setMessage,
  }), [ask]);

  useEffect(() => {
    if (open) ref.current?.showModal();
  }, [open]);
  useEffect(() => {
    if (!message) return;
    const timer = setTimeout(() => setMessage(""), 6000);
    return () => clearTimeout(timer);
  }, [message]);

  const close = (result: string | null) => {
    ref.current?.close();
    open?.answer(result);
    setOpen(null);
  };
  const q = open?.question;
  return (
    <DialogContext.Provider value={dialogs}>
      {children}
      {q && (
        <dialog ref={ref} className="ask" aria-labelledby="ask-title" onCancel={(event) => { event.preventDefault(); close(null); }}>
          <form onSubmit={(event) => { event.preventDefault(); close(value); }}>
            <h2 id="ask-title">{q.title}</h2>
            {q.text && <p>{q.text}</p>}
            {q.label && (
              <label className="field">
                {q.label}
                <input autoFocus type={q.type ?? "text"} value={value} onChange={(event) => setValue(event.target.value)} />
              </label>
            )}
            <div className="ask-actions">
              <button type="button" onClick={() => close(null)}>{t("Cancelar")}</button>
              <button className={q.danger ? "danger solid" : "primary"} disabled={!!q.label && !q.optional && !value.trim()}>{q.action}</button>
            </div>
          </form>
        </dialog>
      )}
      <div className="toast" role="status" hidden={!message}>{message}</div>
    </DialogContext.Provider>
  );
}
