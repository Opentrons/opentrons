import { useEffect, useRef } from 'react'
import { useFrame, useThree } from '@react-three/fiber'
import { MathUtils, Vector3 } from 'three'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'

import {
  PRESET_DIRECTIONS,
  SIDE_VIEW_HEIGHT_MM,
  getBoxCornersScene,
  getExtentsOnView,
  getFitZoom,
  getViewAxes,
} from '../geometry/camera'
import { clamp01, deckToScene, easeInOutCubic } from '../geometry/math'

import type { CameraPreset } from '../geometry/camera'
import type { Vec3 } from '../geometry/types'

export type { CameraPreset } from '../geometry/camera'

/** Headroom around the content so it is not flush with the viewport edge. */
const FIT_MARGIN = 0.9
/** Spotlight framing is tighter than a deck view, so the slot fills the view. */
const SPOTLIGHT_MARGIN = 0.8
const TRANSITION_MS = 700
/** Distance from the orbit target to the camera. Orthographic, so it only sets depth range. */
const CAMERA_DISTANCE_MM = 3000
/** Extra room beyond the deck edge the orbit target may travel. */
const TARGET_MARGIN_MM = 40
const MAX_TARGET_HEIGHT_MM = 300
const MAX_POLAR_DEG = 80
const MAX_AZIMUTH_RAD = Math.PI / 2
/** Zoom limits, as multiples of the deck-fit zoom. */
const MIN_ZOOM_FACTOR = 0.5
const MAX_ZOOM_FACTOR = 12

export interface DeckBounds {
  minX: number
  maxX: number
  minY: number
  maxY: number
}

export type CameraCommand =
  | { kind: 'preset'; preset: CameraPreset; nonce: number }
  | {
      kind: 'spotlight'
      /** Deck-space box of the slot and what stands on it. */
      min: Vec3
      max: Vec3
      nonce: number
    }

interface CameraRigProps {
  command: CameraCommand
  bounds: DeckBounds
  /** Deck-space box of the whole deck, used for the default fit. */
  deckBox: { min: Vec3; max: Vec3 }
}

interface Transition {
  fromPosition: Vector3
  fromTarget: Vector3
  fromZoom: number
  toPosition: Vector3
  toTarget: Vector3
  toZoom: number
  startedAt: number
}

/**
 * Orthographic camera constrained to the deck. The user can rotate within
 * limits, zoom, and pan within the deck. Presets and spotlights animate the
 * camera to a new framing rather than cutting to it.
 */
export function CameraRig(props: CameraRigProps): null {
  const { command, bounds, deckBox } = props
  const { camera, gl, size } = useThree()
  const controlsRef = useRef<OrbitControls | null>(null)
  const transitionRef = useRef<Transition | null>(null)
  const deckFitRef = useRef<{ zoom: number; viewportHeight: number }>({
    zoom: 0,
    viewportHeight: 0,
  })
  const zoomLimitsRef = useRef<{ min: number; max: number }>({ min: 0, max: 0 })
  const hasFramedRef = useRef(false)

  useEffect(() => {
    const controls = new OrbitControls(camera, gl.domElement)
    controls.enableDamping = false
    controls.screenSpacePanning = true
    controls.minPolarAngle = 0
    controls.maxPolarAngle = MathUtils.degToRad(MAX_POLAR_DEG)
    controls.minAzimuthAngle = -MAX_AZIMUTH_RAD
    controls.maxAzimuthAngle = MAX_AZIMUTH_RAD

    const clampTarget = (): void => {
      const target = controls.target
      target.x = MathUtils.clamp(
        target.x,
        bounds.minX - TARGET_MARGIN_MM,
        bounds.maxX + TARGET_MARGIN_MM
      )
      // Scene z is the negated deck y.
      target.z = MathUtils.clamp(
        target.z,
        -(bounds.maxY + TARGET_MARGIN_MM),
        -(bounds.minY - TARGET_MARGIN_MM)
      )
      target.y = MathUtils.clamp(target.y, 0, MAX_TARGET_HEIGHT_MM)
    }
    const onChange = (): void => {
      clampTarget()
      const { min, max } = zoomLimitsRef.current
      if (max > 0) {
        if (camera.zoom < min) camera.zoom = min
        if (camera.zoom > max) camera.zoom = max
        camera.updateProjectionMatrix()
      }
    }
    // A user drag or zoom cancels any camera animation in progress.
    const onStart = (): void => {
      transitionRef.current = null
    }
    controls.addEventListener('change', onChange)
    controls.addEventListener('start', onStart)
    controlsRef.current = controls

    return () => {
      controls.removeEventListener('change', onChange)
      controls.removeEventListener('start', onStart)
      controls.dispose()
      controlsRef.current = null
    }
  }, [camera, gl, bounds])

  // Keep the framing when the viewport changes: the same share of the deck stays visible.
  useEffect(() => {
    const previous = deckFitRef.current
    const topAxes = getViewAxes(PRESET_DIRECTIONS.top)
    const fit = getFitZoom(
      getExtentsOnView(
        getBoxCornersScene(deckBox.min, deckBox.max),
        topAxes.right,
        topAxes.up
      ),
      size,
      FIT_MARGIN
    )
    if (previous.zoom > 0 && previous.viewportHeight > 0 && fit > 0) {
      camera.zoom *= size.height / previous.viewportHeight
    }
    deckFitRef.current = { zoom: fit, viewportHeight: size.height }
    zoomLimitsRef.current = {
      min: fit * MIN_ZOOM_FACTOR,
      max: fit * MAX_ZOOM_FACTOR,
    }
    camera.updateProjectionMatrix()
  }, [camera, size, deckBox])

  useEffect(() => {
    const controls = controlsRef.current
    if (controls == null) return

    const fromPosition = camera.position.clone()
    const fromTarget = controls.target.clone()
    const fromZoom = camera.zoom

    let direction: Vector3
    let box: { min: Vec3; max: Vec3 }
    let margin = FIT_MARGIN
    let toTarget: Vector3

    if (command.kind === 'preset') {
      direction = PRESET_DIRECTIONS[command.preset].clone()
      box = deckBoxForPreset(command.preset, deckBox)
      toTarget = new Vector3(...deckToScene(boxCenter(box)))
    } else {
      // A spotlight keeps the current viewing angle and frames the slot.
      direction = fromPosition.clone().sub(fromTarget)
      if (direction.lengthSq() === 0) direction = PRESET_DIRECTIONS.iso.clone()
      box = { min: command.min, max: command.max }
      margin = SPOTLIGHT_MARGIN
      toTarget = new Vector3(...deckToScene(boxCenter(box)))
    }
    direction.normalize()
    const { right, up } = getViewAxes(direction)
    const extents = getExtentsOnView(
      getBoxCornersScene(box.min, box.max),
      right,
      up
    )
    const fitZoom = getFitZoom(extents, size, margin)
    const toZoom =
      fitZoom > 0
        ? MathUtils.clamp(
            fitZoom,
            zoomLimitsRef.current.min,
            zoomLimitsRef.current.max
          )
        : fromZoom

    const toPosition = toTarget
      .clone()
      .add(direction.multiplyScalar(CAMERA_DISTANCE_MM))

    if (!hasFramedRef.current) {
      // The first framing snaps, so the view does not start zoomed out.
      hasFramedRef.current = true
      transitionRef.current = null
      camera.position.copy(toPosition)
      controls.target.copy(toTarget)
      camera.zoom = toZoom
      camera.updateProjectionMatrix()
      controls.update()
      return
    }

    transitionRef.current = {
      fromPosition,
      fromTarget,
      fromZoom,
      toPosition,
      toTarget,
      toZoom,
      startedAt: performance.now(),
    }
    // Keyed on the nonce so the same preset can be re-applied.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [command.nonce])

  useFrame(() => {
    const controls = controlsRef.current
    const transition = transitionRef.current
    if (controls == null || transition == null) return

    const progress = clamp01(
      (performance.now() - transition.startedAt) / TRANSITION_MS
    )
    const eased = easeInOutCubic(progress)
    camera.position.lerpVectors(
      transition.fromPosition,
      transition.toPosition,
      eased
    )
    controls.target.lerpVectors(
      transition.fromTarget,
      transition.toTarget,
      eased
    )
    camera.zoom = MathUtils.lerp(transition.fromZoom, transition.toZoom, eased)
    camera.updateProjectionMatrix()
    controls.update()

    if (progress >= 1) transitionRef.current = null
  })

  return null
}

/** The content a preset frames. Side and iso views include the tallest deck objects. */
function deckBoxForPreset(
  preset: CameraPreset,
  deckBox: { min: Vec3; max: Vec3 }
): { min: Vec3; max: Vec3 } {
  if (preset === 'top') return deckBox
  return {
    min: deckBox.min,
    max: { ...deckBox.max, z: SIDE_VIEW_HEIGHT_MM },
  }
}

function boxCenter(box: { min: Vec3; max: Vec3 }): Vec3 {
  return {
    x: (box.min.x + box.max.x) / 2,
    y: (box.min.y + box.max.y) / 2,
    z: (box.min.z + box.max.z) / 2,
  }
}
