import { type ReactNode, useEffect, useRef } from "react"

interface Props {
  title: string
  cancel: () => void
  busy: boolean
  children: ReactNode
  action?: ReactNode
}

export function Confirmation({ title, cancel, busy, children, action }: Props) {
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
      {children}
      <div className="job-actions">
        <button disabled={busy} onClick={cancel}>
          取消
        </button>
        {action}
      </div>
    </dialog>
  )
}
