"use client";

import { X } from "lucide-react";
import { useLayoutEffect, useRef, type ReactNode } from "react";

/** A panel over the right-hand side. The native dialog brings the focus trap and Escape. */
export function Sheet({ title, onClose, actions, children }: {
  title: string;
  onClose: () => void;
  actions?: ReactNode;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  // Before the contents' own effects, which may need to measure or scroll.
  useLayoutEffect(() => {
    const dialog = ref.current;
    if (dialog && !dialog.open) {
      dialog.showModal();
      // Focus belongs to the panel, not to whichever button happens to come first.
      dialog.focus();
    }
    return () => dialog?.close();
  }, []);

  return (
    <dialog
      ref={ref}
      className="sheet"
      tabIndex={-1}
      aria-label={title}
      onCancel={(event) => { event.preventDefault(); onClose(); }}
      onClick={(event) => { if (event.target === event.currentTarget) onClose(); }}
      // Escape closes the sheet and must not also stop Ray.
      onKeyDown={(event) => { if (event.key === "Escape") event.stopPropagation(); }}
    >
      <div className="sheet-body">
        <header className="sheet-head">
          <h2>{title}</h2>
          {actions}
          <button type="button" className="icon-button" onClick={onClose} aria-label="Close"><X /></button>
        </header>
        {children}
      </div>
    </dialog>
  );
}
