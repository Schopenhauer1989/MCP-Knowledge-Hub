import { useMemo } from "react"
import { useTranslation } from "react-i18next"
import en from "./locales/en.json"
import type { Schema } from "./resource"

export const retrievalStages = ["dense", "bm25", "fusion", "rerank", "context"]

function formatters(language: string) {
  const number = new Intl.NumberFormat(language, { maximumSignificantDigits: 21 }).format
  const percent = new Intl.NumberFormat(language, { style: "percent", maximumFractionDigits: 3 }).format
  const rawPercent = new Intl.NumberFormat(language, { style: "percent", maximumSignificantDigits: 21 }).format
  const rounded = new Intl.NumberFormat(language, { maximumFractionDigits: 3 }).format
  const ms = (amount: number) => rounded(amount) + " ms"
  const date = (timestamp: string | Date) => new Date(timestamp).toLocaleString(language)
  return { number, rounded, percent, rawPercent, ms, date }
}

export function useDisplay() {
  const {
    t,
    i18n: { language },
  } = useTranslation()
  const formats = useMemo(() => formatters(language), [language])
  function label(group: keyof typeof en.codes, code: string, lng = language) {
    return Object.hasOwn(en.codes[group], code) ? t(`codes.${group}.${code}`, { lng }) : undefined
  }
  function describe(group: keyof typeof en.codes, code?: string | null, fallback?: string) {
    if (!code) return fallback ?? ""
    const text = label(group, code) ?? fallback
    return text && text !== code ? `${text} (${code})` : code
  }
  function identify(group: keyof typeof en.codes, code: string) {
    const text = label(group, code)
    return text ? `${code} (${text})` : code
  }
  function failure(error: Schema["ContractError"]) {
    return describe("stage", error.stage) + " · " + describe("error", error.code, error.safe_message)
  }
  return { t, language, label, describe, identify, failure, ...formats }
}
