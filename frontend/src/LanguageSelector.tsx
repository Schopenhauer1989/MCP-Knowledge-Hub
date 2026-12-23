import { languages } from "./i18n"
import { Languages } from "lucide-react"
import { useTranslation } from "react-i18next"

export function LanguageSelector() {
  const { t, i18n } = useTranslation()
  return (
    <label className="language">
      <Languages />
      <select
        aria-label={t("common.language")}
        value={i18n.language}
        onChange={(event) => void i18n.changeLanguage(event.target.value)}
      >
        {Object.entries(languages).map(([code, name]) => (
          <option key={code} lang={code} value={code}>
            {name}
          </option>
        ))}
      </select>
    </label>
  )
}
