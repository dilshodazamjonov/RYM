import { useEffect, useState } from 'react'

export type View = 'staff' | 'manager' | 'floor' | 'replay'

/** Manager workspace views: Overview and Floor analytics share the full-recording summary. */
export const isManagerView = (view: View): boolean => view === 'manager' || view === 'floor'

function parse(hash: string): View {
  const v = hash.replace(/^#\/?/, '')
  return v === 'staff' || v === 'manager' || v === 'floor' ? v : 'replay'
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
