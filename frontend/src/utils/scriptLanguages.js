export const DEFAULT_SCRIPT_LANGUAGE = 'python'

// Import previews can open before any request capabilities have loaded.
const fallbackLanguages = [
  { id: DEFAULT_SCRIPT_LANGUAGE, label: 'Python', executable: true },
  { id: 'javascript', label: 'JavaScript', executable: false }
]

export function scriptLanguageOptions(capability, currentLanguage) {
  const known = capability?.languages || fallbackLanguages
  if (!currentLanguage || known.some(option => option.id === currentLanguage)) return known
  return [...known, { id: currentLanguage, label: currentLanguage, executable: false }]
}
