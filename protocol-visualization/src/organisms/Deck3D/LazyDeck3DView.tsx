import { lazy, Suspense } from 'react'

import type { Deck3DViewProps } from './index'

// three.js and react-three-fiber are only fetched once a 3D view is actually rendered.
const Deck3DScene = lazy(async () => {
  const module = await import('./index')
  return { default: module.Deck3DView }
})

/**
 * `Deck3DView` for consumers of the package entry point. It is a plain
 * component, so consumers can import the package without fetching three.js.
 */
export function LazyDeck3DView(props: Deck3DViewProps): JSX.Element {
  return (
    <Suspense fallback={null}>
      <Deck3DScene {...props} />
    </Suspense>
  )
}
