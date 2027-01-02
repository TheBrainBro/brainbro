import { LanguageDescription } from '@codemirror/language'
import { languages } from '@codemirror/language-data'
import { highlightTree, tagHighlighter, tags } from '@lezer/highlight'

/*
 * The grammars behind code block colors, loaded apart from the app (see
 * lib/codeHighlight): the list of languages here, and each grammar in a
 * chunk of its own, as the Markdown editor loads them.
 */

/** A colored stretch of a code block: `code.slice(from, to)` gets `className`. */
export type CodeSpan = { from: number; to: number; className: string }

// The Markdown editor's palette (notes/NoteEditor `highlight`), as classes.
const highlighter = tagHighlighter([
  { tag: [tags.keyword, tags.controlKeyword, tags.modifier], class: 'code-keyword' },
  { tag: [tags.string, tags.regexp, tags.special(tags.string)], class: 'code-string' },
  { tag: [tags.number, tags.bool, tags.null, tags.atom], class: 'code-number' },
  { tag: [tags.comment, tags.lineComment, tags.blockComment], class: 'code-comment' },
  {
    tag: [tags.function(tags.variableName), tags.function(tags.propertyName)],
    class: 'code-function',
  },
  { tag: [tags.typeName, tags.className, tags.tagName], class: 'code-type' },
])

/**
 * The language a fence names: by name or alias (`js`, `Python`), else by
 * file extension (`py`, `rs`). The Markdown editor matches it the same way.
 */
export function codeLanguage(name: string) {
  return (
    LanguageDescription.matchLanguageName(languages, name, true) ??
    (/^[\w+-]+$/.test(name) ? LanguageDescription.matchFilename(languages, `code.${name}`) : null)
  )
}

/**
 * The colored spans of `code`: null if no grammar knows `language`,
 * undefined while its grammar isn't loaded (see `load`).
 */
export function spans(code: string, language: string): CodeSpan[] | null | undefined {
  const description = codeLanguage(language)
  if (!description) return null
  const support = description.support
  if (!support) return undefined
  const found: CodeSpan[] = []
  highlightTree(support.language.parser.parse(code), highlighter, (from, to, className) => {
    found.push({ from, to, className })
  })
  return found
}

/** Loads the grammar for `language`: true once it can color, false if it can't. */
export function load(language: string): Promise<boolean> {
  const description = codeLanguage(language)
  if (!description) return Promise.resolve(false)
  return description.load().then(
    () => true,
    () => false,
  )
}

/**
 * The languages a code block can take, to suggest them: what goes after the
 * fence (one word, or the fence would read only its first) and its name.
 */
export function choices(): { value: string; label: string }[] {
  return languages
    .flatMap((language) => {
      const value = [language.name.toLowerCase(), ...language.alias].find((a) => !/\s/.test(a))
      return value ? [{ value, label: language.name }] : []
    })
    .sort((a, b) => a.label.localeCompare(b.label))
}
