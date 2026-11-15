import type { LocaleObject } from '@nuxtjs/i18n'

/**
 * @memo file put at frontend/i18n/locales
 *
 * Only the languages the app is actually translated into: the portal language is
 * matched against this list, anything else falls back to the default locale.
 */
export const contentLocales: LocaleObject[] = [
  { code: 'en', name: 'English', file: 'en.json' },
  { code: 'ru', name: 'Русский', file: 'ru.json' }
]
