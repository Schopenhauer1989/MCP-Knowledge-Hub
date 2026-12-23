import { useState, type ComponentProps } from "react"
import { useTranslation } from "react-i18next"

export function Form({ onSubmit, children, ...props }: Omit<ComponentProps<"form">, "noValidate" | "onInput">) {
  const { t } = useTranslation()
  const [issue, setIssue] = useState<"file" | "required" | "variant" | "positiveInteger">()
  return (
    <form
      {...props}
      noValidate
      onInput={() => setIssue(undefined)}
      onSubmit={(event) => {
        const field = event.currentTarget.querySelector<HTMLInputElement | HTMLTextAreaElement>(
          ":is(input, textarea):invalid",
        )
        if (!field) return onSubmit?.(event)
        event.preventDefault()
        field.focus()
        setIssue(
          field.type === "file"
            ? "file"
            : field.validity.valueMissing
              ? "required"
              : field.validity.patternMismatch
                ? "variant"
                : "positiveInteger",
        )
      }}
    >
      {children}
      {issue && <div role="alert">{t(`validation.${issue}`)}</div>}
    </form>
  )
}

export function FileInput({ onChange, ...props }: Omit<ComponentProps<"input">, "type">) {
  const { t } = useTranslation()
  const [names, setNames] = useState<string[]>([])
  return (
    <span className="file-input">
      <span aria-hidden="true">{names.length ? names.join(t("common.separator")) : t("common.chooseFile")}</span>
      <input
        {...props}
        type="file"
        onChange={(event) => {
          setNames(Array.from(event.target.files ?? [], (file) => file.name))
          onChange?.(event)
        }}
      />
    </span>
  )
}
