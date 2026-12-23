import i18n from "i18next"
import { initReactI18next } from "react-i18next"
import en from "./locales/en.json"
import zhCN from "./locales/zh-CN.json"
import ja from "./locales/ja.json"
import languages from "./languages.json"

export { languages }
const preference = "knowledge-hub.language"

function initialLanguage() {
  try {
    const language = localStorage.getItem(preference)
    return language && Object.hasOwn(languages, language) ? language : "en"
  } catch {
    return "en"
  }
}

i18n.on("languageChanged", (language) => {
  document.documentElement.lang = language
  try {
    localStorage.setItem(preference, language)
  } catch {
    return
  }
})

void i18n.use(initReactI18next).init({
  resources: { en: { translation: en }, "zh-CN": { translation: zhCN }, ja: { translation: ja } } satisfies Record<
    keyof typeof languages,
    { translation: object }
  >,
  lng: initialLanguage(),
  fallbackLng: "en",
  interpolation: { escapeValue: false },
})
