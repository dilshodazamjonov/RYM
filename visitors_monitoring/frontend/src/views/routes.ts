import { useEffect, useState } from 'react'

export type View = 'staff' | 'manager' | 'replay'

function parse(hash: string): View {
  const v = hash.replace(/^#\/?/, '')
  return v === 'staff' || v === 'manager' ? v : 'replay'
}

/** Hash routing keeps every view one click (and one URL) away without a router. */
export function useView(): View {
  const [view, setView] = useState<View>(() => parse(window.location.hash))
  useEffect(() => {
    const onChange = () => setView(parse(window.location.hash))
    window.addEventListener('hashchange', onChange)
    return () => window.removeEventListener('hashchange', onChange)
  }, [])
  return view
}
