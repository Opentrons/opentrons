/* oxlint-disable react/no-unknown-property -- react-three-fiber scene graph uses three.js intrinsic elements (boxGeometry, meshStandardMaterial, ...) */
import { forwardRef, useEffect, useMemo } from 'react'
import { BoxGeometry, EdgesGeometry } from 'three'

import { deckBoxToScene, deckToScene } from '../geometry/math'

import type { Mesh } from 'three'
import type { ReactNode } from 'react'
import type { Vec3 } from '../geometry/types'

interface Box3DProps {
  /** Minimum corner in parent-local deck coordinates. */
  min: Vec3
  /** Size in deck mm (x, y along deck, z up). */
  size: { x: number; y: number; z: number }
  color: string
  opacity?: number
  outlineColor?: string
  onClick?: () => void
  /** Deck slot this box belongs to. Used to dim everything outside a spotlight. */
  slotId?: string
  onPointerOver?: () => void
  onPointerOut?: () => void
  children?: ReactNode
}

/**
 * A box specified in deck coordinates (min corner and size) and rendered in
 * scene coordinates. Mesh is exposed by ref so callers can animate material
 * color or transform.
 */
export const Box3D = forwardRef<Mesh, Box3DProps>(function Box3D(
  {
    min,
    size,
    color,
    opacity = 1,
    outlineColor,
    onClick,
    slotId,
    onPointerOver,
    onPointerOut,
    children,
  },
  ref
) {
  const center = {
    x: min.x + size.x / 2,
    y: min.y + size.y / 2,
    z: min.z + size.z / 2,
  }
  const [sx, sy, sz] = deckBoxToScene(size.x, size.y, size.z)
  const position = deckToScene(center)
  const transparent = opacity < 1

  const edges = useMemo(
    () =>
      outlineColor != null
        ? new EdgesGeometry(new BoxGeometry(sx, sy, sz))
        : null,
    [outlineColor, sx, sy, sz]
  )

  useEffect(() => {
    return () => {
      edges?.dispose()
    }
  }, [edges])

  return (
    <group>
      <mesh
        ref={ref}
        position={position}
        userData={slotId != null ? { slotId } : undefined}
        onPointerOver={
          onPointerOver != null
            ? event => {
                event.stopPropagation()
                onPointerOver()
              }
            : undefined
        }
        onPointerOut={
          onPointerOut != null
            ? () => {
                onPointerOut()
              }
            : undefined
        }
        onClick={
          onClick != null
            ? event => {
                event.stopPropagation()
                onClick()
              }
            : undefined
        }
      >
        <boxGeometry args={[sx, sy, sz]} />
        <meshStandardMaterial
          color={color}
          opacity={opacity}
          transparent={transparent}
          depthWrite={!transparent}
          roughness={0.85}
          metalness={0}
        />
      </mesh>
      {edges != null ? (
        <lineSegments position={position}>
          <primitive object={edges} attach="geometry" />
          <lineBasicMaterial color={outlineColor} />
        </lineSegments>
      ) : null}
      {children}
    </group>
  )
})
