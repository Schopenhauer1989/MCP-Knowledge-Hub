import { useTranslation } from "react-i18next"
import { type ReactNode, useEffect, useRef } from "react"
import { LanguageSelector } from "./LanguageSelector"

interface Props {
  title: string
  cancel: () => void
  busy: boolean
  children: ReactNode
  action?: ReactNode
}

export function Confirmation({ title, cancel, busy, children, action }: Props) {
  const { t } = useTranslation()
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => dialog.current?.showModal(), [])
  return (
    <dialog
      ref={dialog}
      aria-label={title}
      className="impact"
      onCancel={(event) => {
        event.preventDefault()
        if (!busy) cancel()
      }}
    >
      <h2>{title}</h2>
      <LanguageSelector />
      {children}
      <div className="job-actions">
        <button disabled={busy} onClick={cancel}>
          {t("common.cancel")}
        </button>
        {action}
      </div>
    </dialog>
  )
}
