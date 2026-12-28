import { useEffect, useId, useRef, useState, type KeyboardEvent } from 'react'
import { createPortal } from 'react-dom'
import { api, queryString } from '../api'

type Props = {
  value: string
  onValueChange: (value: string) => void
  placeholder?: string
  autoFocus?: boolean
} & (
  | { ledgerId: string; field: string; options?: never }
  | { options: readonly string[]; ledgerId?: never; field?: never }
)

export default function SuggestionInput({ value, onValueChange, placeholder, autoFocus, ledgerId, field, options }: Props) {
  const id = useId()
  const input = useRef<HTMLInputElement>(null)
  const popup = useRef<HTMLDivElement>(null)
  const [editing, setEditing] = useState(false)
  const [composing, setComposing] = useState(false)
  const [highlight, setHighlight] = useState(-1)
  const [result, setResult] = useState<{ url: string; items: string[] }>()
  const keyword = value.trim().toLowerCase()
  const searching = editing && !composing && Boolean(keyword)
  const url = searching && ledgerId && field
    ? `/ledgers/${ledgerId}/field-suggestions/${field}${queryString({ q: keyword })}`
    : ''

  useEffect(() => {
    if (!url) return
    const request = new AbortController()
    const timer = window.setTimeout(() => {
      api<string[]>(url, { signal: request.signal })
        .then((items) => {
          if (!request.signal.aborted) setResult({ url, items })
        })
        .catch(() => {
          // Keep manual entry available if suggestions cannot be loaded.
        })
    }, 150)
    return () => {
      window.clearTimeout(timer)
      request.abort()
    }
  }, [url])

  const matches = searching && options
    ? [...new Set(options.map((option) => option.trim()))]
        .filter((option) => option.toLowerCase() !== keyword && option.toLowerCase().includes(keyword))
        .sort((a, b) => a.toLowerCase().indexOf(keyword) - b.toLowerCase().indexOf(keyword))
        .slice(0, 8)
    : url && result?.url === url ? result.items : []
  const rect = matches.length ? input.current?.getBoundingClientRect() : undefined
  const open = Boolean(rect)
  const active = open && highlight >= 0 && highlight < matches.length

  useEffect(() => {
    if (!open) return
    const closeOnScroll = (event: Event) => {
      if (event.target instanceof Node && popup.current?.contains(event.target)) return
      setEditing(false)
    }
    window.addEventListener('scroll', closeOnScroll, true)
    window.addEventListener('resize', closeOnScroll)
    return () => {
      window.removeEventListener('scroll', closeOnScroll, true)
      window.removeEventListener('resize', closeOnScroll)
    }
  }, [open])

  function select(option: string) {
    onValueChange(option)
    setEditing(false)
    setHighlight(-1)
  }

  function handleKey(event: KeyboardEvent<HTMLInputElement>) {
    if (composing || event.nativeEvent.isComposing) return
    if (event.key === 'Escape' && editing) {
      setEditing(false)
      return
    }
    if (!open) return
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      const direction = event.key === 'ArrowDown' ? 1 : -1
      const index = active ? highlight + direction : direction === 1 ? 0 : matches.length - 1
      const next = (index + matches.length) % matches.length
      setHighlight(next)
      document.getElementById(`${id}-${next}`)?.scrollIntoView?.({ block: 'nearest' })
    } else if (event.key === 'Enter' && active) {
      event.preventDefault()
      select(matches[highlight])
    }
  }

  const placeAbove = rect && window.innerHeight - rect.bottom < Math.min(matches.length * 32 + 8, 220)
    && rect.top > window.innerHeight - rect.bottom

  return (
    <>
      <input
        ref={input}
        value={value}
        placeholder={placeholder}
        autoFocus={autoFocus}
        autoComplete="off"
        role="combobox"
        aria-autocomplete="list"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        aria-activedescendant={active ? `${id}-${highlight}` : undefined}
        onChange={(event) => {
          onValueChange(event.target.value)
          setEditing(true)
          setHighlight(-1)
        }}
        onCompositionStart={() => setComposing(true)}
        onCompositionEnd={() => setComposing(false)}
        onBlur={() => setEditing(false)}
        onKeyDown={handleKey}
      />
      {rect && createPortal(
        <div
          ref={popup}
          id={id}
          role="listbox"
          aria-label="输入建议"
          className="field-suggestions"
          style={{
            left: rect.left,
            width: rect.width,
            top: placeAbove ? undefined : rect.bottom + 4,
            bottom: placeAbove ? window.innerHeight - rect.top + 4 : undefined,
            maxHeight: Math.min(220, (placeAbove ? rect.top : window.innerHeight - rect.bottom) - 8),
          }}
        >
          {matches.map((option, index) => (
            <div
              key={option}
              id={`${id}-${index}`}
              role="option"
              aria-selected={index === highlight}
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => select(option)}
            >
              {option}
            </div>
          ))}
        </div>,
        document.body,
      )}
    </>
  )
}
