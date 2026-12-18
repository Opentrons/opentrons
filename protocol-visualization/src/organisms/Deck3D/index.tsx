/* oxlint-disable react/no-unknown-property -- react-three-fiber scene graph uses three.js intrinsic elements (boxGeometry, meshStandardMaterial, ...) */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Canvas, useFrame } from '@react-three/fiber'

import {
  FLEX_ROBOT_TYPE,
  THERMOCYCLER_MODULE_TYPE,
  getDeckDefFromRobotType,
  getPipetteNameSpecs,
} from '@opentrons/shared-data'

import styles from './deck3d.module.css'
import { CAMERA_TOOLBAR_PRESETS } from './geometry/camera'
import {
  getLabwareDimensionsMm,
  getLabwareFrontLeftBottomOffset,
  getSlotFootprint,
} from './geometry/placement'
import { getScenePose, getStepMotionFromPoses } from './geometry/pose'
import { EMPTY_POSE } from './geometry/types'
import { CameraRig } from './scene/CameraRig'
import { DeckChassis } from './scene/DeckChassis'
import { FocusDimmer } from './scene/FocusDimmer'
import { GripperView } from './scene/GripperView'
import { LabwareView } from './scene/LabwareView'
import { ModuleView } from './scene/ModuleView'
import { PipetteView } from './scene/PipetteView'
import { SCENE_COLORS } from './scene/sceneStyle'
import { SlotHighlight } from './scene/SlotHighlight'

import type { RefObject } from 'react'
import type { Visualizer3DProps } from './contract'
import type { Vec3 } from './geometry/types'
import type { CameraCommand, CameraPreset, DeckBounds } from './scene/CameraRig'
import type { LabwareGripFootprint } from './scene/GripperView'
import type { SceneHover } from './scene/LabwareView'
import type { SceneTween } from './scene/tween'

import { DEFAULT_CAD_ASSET_BASE_URL } from './assets/cadAssets'
import { CadAssetBaseUrlContext } from './assets/useCadInstance'

export type { Visualizer3DProps } from './contract'
export type Deck3DViewProps = Visualizer3DProps

/** Height of the labware stacks a spotlight frames, in mm. */
const SLOT_CONTENT_HEIGHT_MM = 220
/** Camera distance to the deck. Scene units are mm. */
const CAMERA_DISTANCE_MM = 3000

/**
 * Lightweight FPS counter that writes directly to a DOM ref every 500 ms so
 * it adds zero React re-renders to the render loop.
 */
function FpsMonitor({
  targetRef,
}: {
  targetRef: RefObject<HTMLDivElement | null>
}): null {
  const framesRef = useRef(0)
  const lastSampleRef = useRef(performance.now())
  useFrame(() => {
    framesRef.current += 1
    const now = performance.now()
    const elapsed = now - lastSampleRef.current
    if (elapsed >= 500) {
      const fps = Math.round((framesRef.current * 1000) / elapsed)
      if (targetRef.current != null) {
        targetRef.current.textContent = `${fps} FPS`
      }
      framesRef.current = 0
      lastSampleRef.current = now
    }
  })
  return null
}

/**
 * 3D view of a protocol on a Flex. It shares step selection and playback with
 * the 2D view. Each step animates from the previous pose to its own pose along
 * a motion that takes its real-time duration, scaled by the playback speed.
 */
export function Deck3DView(props: Deck3DViewProps): JSX.Element {
  const {
    commands,
    currentCommandIndex,
    invariantContext,
    robotType,
    liquids,
    isPlaying,
    milliSecondsPerFrame,
    selectedSlot,
    onSelectSlot,
    onStepAdvance,
    assetBaseUrl = DEFAULT_CAD_ASSET_BASE_URL,
  } = props
  const { t } = useTranslation('protocol_visualization')

  const deckDefinition = useMemo(
    () => getDeckDefFromRobotType(robotType),
    [robotType]
  )
  const [cornerX, cornerY] = deckDefinition.cornerOffsetFromOrigin
  const [deckWidth, deckDepth] = deckDefinition.dimensions
  const bounds: DeckBounds = useMemo(
    () => ({
      minX: cornerX,
      maxX: cornerX + deckWidth,
      minY: cornerY,
      maxY: cornerY + deckDepth,
    }),
    [cornerX, cornerY, deckWidth, deckDepth]
  )
  const deckBox = useMemo(
    () => ({
      min: { x: cornerX, y: cornerY, z: 0 },
      max: { x: cornerX + deckWidth, y: cornerY + deckDepth, z: 0 },
    }),
    [cornerX, cornerY, deckWidth, deckDepth]
  )
  const deckCenter: Vec3 = useMemo(
    () => ({
      x: cornerX + deckWidth / 2,
      y: cornerY + deckDepth / 2,
      z: 0,
    }),
    [cornerX, cornerY, deckWidth, deckDepth]
  )

  const currentPose = useMemo(
    () =>
      getScenePose({
        commands,
        index: currentCommandIndex,
        invariantContext,
        deckDefinition,
        liquids,
      }),
    [commands, currentCommandIndex, invariantContext, deckDefinition, liquids]
  )
  const previousPose = useMemo(
    () =>
      getScenePose({
        commands,
        index: currentCommandIndex - 1,
        invariantContext,
        deckDefinition,
        liquids,
      }),
    [commands, currentCommandIndex, invariantContext, deckDefinition, liquids]
  )
  const motion = useMemo(
    () =>
      getStepMotionFromPoses({
        commands,
        index: currentCommandIndex,
        previousPose,
        nextPose: currentPose,
        invariantContext,
      }),
    [commands, currentCommandIndex, previousPose, currentPose, invariantContext]
  )

  // Real-time motion, scaled by playback speed. 1000 ms per step is 1x.
  const speedFactor = milliSecondsPerFrame > 0 ? milliSecondsPerFrame / 1000 : 1
  const speedRef = useRef(speedFactor)
  speedRef.current = speedFactor
  const stepDurationMs =
    currentCommandIndex >= 0 ? motion.durationMs * speedFactor : 0

  const footprints: Record<string, LabwareGripFootprint> = useMemo(() => {
    const result: Record<string, LabwareGripFootprint> = {}
    Object.values(invariantContext.labwareEntities).forEach(entity => {
      const dims = getLabwareDimensionsMm(entity.def)
      const flb = getLabwareFrontLeftBottomOffset(entity.def)
      result[entity.id] = {
        topCenterOffset: {
          x: flb.x + dims.x / 2,
          y: flb.y + dims.y / 2,
          z: flb.z + dims.z,
        },
        size: dims,
      }
    })
    return result
    // labwareEntities is derived from invariantContext each render, so depend on the source.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [invariantContext])

  // Scene objects read this ref every frame. Changing a step only rewrites it.
  const tweenRef = useRef<SceneTween>({
    prev: EMPTY_POSE,
    next: EMPTY_POSE,
    motion: { durationMs: 0, path: [], op: { kind: 'none' } },
    startedAt: 0,
    durationMs: 0,
    footprints,
    deckCenter,
  })
  useEffect(() => {
    tweenRef.current = {
      prev: previousPose,
      next: currentPose,
      motion,
      startedAt: performance.now(),
      durationMs: motion.durationMs * speedRef.current,
      footprints,
      deckCenter,
    }
  }, [previousPose, currentPose, motion, footprints, deckCenter])

  // Playback: when a step's motion ends, ask the host for the next command.
  const onStepAdvanceRef = useRef(onStepAdvance)
  useEffect(() => {
    onStepAdvanceRef.current = onStepAdvance
  }, [onStepAdvance])
  useEffect(() => {
    if (!isPlaying || currentCommandIndex < 0) return
    const timeoutId = window.setTimeout(() => {
      onStepAdvanceRef.current?.()
    }, stepDurationMs)
    return () => {
      window.clearTimeout(timeoutId)
    }
  }, [isPlaying, currentCommandIndex, stepDurationMs])

  // Spotlight: a slot is focused by the host (controlled) or by the scene (uncontrolled).
  const [internalSlot, setInternalSlot] = useState<string | null>(null)
  const focusedSlot = selectedSlot !== undefined ? selectedSlot : internalSlot
  const setFocus = useCallback(
    (slotId: string | null) => {
      if (selectedSlot === undefined) setInternalSlot(slotId)
      onSelectSlot?.(slotId)
    },
    [selectedSlot, onSelectSlot]
  )

  const [activePreset, setActivePreset] = useState<CameraPreset>('top')
  const lastPresetRef = useRef<CameraPreset>('top')
  const nonceRef = useRef(0)
  const [cameraCommand, setCameraCommand] = useState<CameraCommand>({
    kind: 'preset',
    preset: 'top',
    nonce: 0,
  })

  const spotlightBox = useMemo(() => {
    if (focusedSlot == null) return null
    const footprint = getSlotFootprint(focusedSlot, deckDefinition)
    if (footprint == null) return null
    return {
      min: footprint.min,
      max: { ...footprint.max, z: SLOT_CONTENT_HEIGHT_MM },
    }
  }, [focusedSlot, deckDefinition])

  // The camera follows the spotlight. Clearing it returns to the last preset.
  useEffect(() => {
    nonceRef.current += 1
    if (spotlightBox != null) {
      setCameraCommand({
        kind: 'spotlight',
        min: spotlightBox.min,
        max: spotlightBox.max,
        nonce: nonceRef.current,
      })
    } else {
      setCameraCommand({
        kind: 'preset',
        preset: lastPresetRef.current,
        nonce: nonceRef.current,
      })
    }
    // Only a change of focus should move the camera. The box follows the focus.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusedSlot])

  const applyPreset = useCallback(
    (preset: CameraPreset) => {
      lastPresetRef.current = preset
      setActivePreset(preset)
      if (focusedSlot != null) {
        setFocus(null)
        return
      }
      nonceRef.current += 1
      setCameraCommand({ kind: 'preset', preset, nonce: nonceRef.current })
    },
    [focusedSlot, setFocus]
  )

  useEffect(() => {
    if (focusedSlot == null) return
    const onKeyDown = (event: KeyboardEvent): void => {
      if (event.key === 'Escape') setFocus(null)
    }
    window.addEventListener('keydown', onKeyDown)
    return () => {
      window.removeEventListener('keydown', onKeyDown)
    }
  }, [focusedSlot, setFocus])

  // Hover: highlight a slot, and show a tooltip for labware and wells.
  const [hoveredSlot, setHoveredSlot] = useState<string | null>(null)
  const [hover, setHover] = useState<SceneHover | null>(null)
  const fpsRef = useRef<HTMLDivElement>(null)

  const tooltip = useMemo(() => {
    if (hover == null) return null
    const labwareState = tweenRef.current.next.labware[hover.labwareId]
    const entity = invariantContext.labwareEntities[hover.labwareId]
    if (labwareState == null || entity == null) return null
    const title = entity.def.metadata.displayName
    const slotLine = t('spotlight_slot', { slot: labwareState.slotId })
    if (hover.wellName == null) {
      return { title, detail: slotLine }
    }
    const volume = labwareState.wells[hover.wellName]?.volumeUl ?? 0
    return {
      title,
      detail: `${t('well_name', { wellName: hover.wellName })} · ${t('well_volume', { volume: Math.round(volume) })}`,
    }
    // Re-read when the pointer moves to a new target. The tween itself is read per frame.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hover, invariantContext, t])

  const labwareIds = Object.values(invariantContext.labwareEntities).map(
    entity => entity.id
  )

  // Slots occupied by a module at the current step (thermocycler in B1 also
  // occupies A1). Used to hide deck slot clips where modules sit.
  const moduleSlotKey = useMemo(() => {
    const slots = new Set<string>()
    Object.entries(currentPose.modules).forEach(([moduleId, mod]) => {
      slots.add(mod.slotId)
      if (
        invariantContext.moduleEntities[moduleId]?.type ===
          THERMOCYCLER_MODULE_TYPE &&
        mod.slotId === 'B1'
      ) {
        slots.add('A1')
      }
    })
    return Array.from(slots).sort().join(',')
  }, [currentPose.modules, invariantContext.moduleEntities])
  const moduleSlotIds = useMemo(
    () => (moduleSlotKey.length > 0 ? moduleSlotKey.split(',') : []),
    [moduleSlotKey]
  )

  const hoveredFootprint =
    hoveredSlot != null ? getSlotFootprint(hoveredSlot, deckDefinition) : null
  const isInteractive = hover != null || hoveredSlot != null

  if (robotType !== FLEX_ROBOT_TYPE) {
    return <div className={styles.unsupported}>{t('view_3d_flex_only')}</div>
  }

  return (
    <div className={styles.deck3d_container}>
      <div className={isInteractive ? styles.canvas_pointer : styles.canvas}>
        <Canvas
          orthographic
          frameloop="always"
          dpr={[1, 2]}
          camera={{
            position: [0, CAMERA_DISTANCE_MM, 0.001],
            zoom: 1,
            near: 1,
            far: 20000,
          }}
          gl={{ antialias: true }}
          onPointerMissed={() => {
            setHover(null)
            setHoveredSlot(null)
          }}
        >
          <CadAssetBaseUrlContext.Provider value={assetBaseUrl}>
            <color attach="background" args={[SCENE_COLORS.background]} />
            <ambientLight intensity={0.55} />
            <hemisphereLight args={['#ffffff', '#cdd5df', 0.45]} />
            <directionalLight position={[300, 1200, 600]} intensity={0.85} />
            <directionalLight position={[-400, 800, -300]} intensity={0.3} />

            <DeckChassis
              deckDefinition={deckDefinition}
              invariantContext={invariantContext}
              moduleSlotIds={moduleSlotIds}
              tween={tweenRef}
              onFocusSlot={slotId => {
                setFocus(slotId)
              }}
              onHoverSlot={setHoveredSlot}
            />

            {labwareIds.map(labwareId => {
              const definition = invariantContext.labwareEntities[labwareId].def
              return (
                <LabwareView
                  key={labwareId}
                  labwareId={labwareId}
                  definition={definition}
                  tween={tweenRef}
                  onFocusSlot={slotId => {
                    setFocus(slotId)
                  }}
                  onHover={setHover}
                />
              )
            })}

            {Object.values(invariantContext.moduleEntities).map(module => (
              <ModuleView
                key={module.id}
                moduleId={module.id}
                moduleType={module.type}
                model={module.model}
                deckDefinition={deckDefinition}
                tween={tweenRef}
                onFocusSlot={slotId => {
                  setFocus(slotId)
                }}
              />
            ))}

            {Object.values(invariantContext.pipetteEntities).map(pipette => (
              <PipetteView
                key={pipette.id}
                pipetteId={pipette.id}
                channels={getPipetteNameSpecs(pipette.name)?.channels ?? 1}
                tween={tweenRef}
              />
            ))}

            <GripperView tween={tweenRef} />

            {hoveredFootprint != null ? (
              <SlotHighlight
                min={hoveredFootprint.min}
                max={hoveredFootprint.max}
              />
            ) : null}

            <FocusDimmer
              focusedSlot={focusedSlot}
              deckKey={currentCommandIndex}
            />

            <CameraRig
              command={cameraCommand}
              bounds={bounds}
              deckBox={deckBox}
            />
            <FpsMonitor targetRef={fpsRef} />
          </CadAssetBaseUrlContext.Provider>
        </Canvas>
      </div>

      <div ref={fpsRef} className={styles.fps_badge} aria-hidden="true">
        -- FPS
      </div>

      <div className={styles.toolbar} role="toolbar" aria-label={t('view_3d')}>
        {CAMERA_TOOLBAR_PRESETS.map(preset => (
          <button
            key={preset}
            type="button"
            className={styles.toolbar_button}
            aria-pressed={focusedSlot == null && activePreset === preset}
            onClick={() => {
              applyPreset(preset)
            }}
          >
            {t(`view_${preset}`)}
          </button>
        ))}
        <button
          type="button"
          className={styles.toolbar_button}
          onClick={() => {
            applyPreset('top')
          }}
        >
          {t('view_reset')}
        </button>
        {focusedSlot != null ? (
          <button
            type="button"
            className={styles.spotlight_label}
            onClick={() => {
              setFocus(null)
            }}
          >
            {t('spotlight_slot', { slot: focusedSlot })} · {t('exit_spotlight')}
          </button>
        ) : null}
      </div>

      {tooltip != null && hover != null ? (
        <div
          className={styles.tooltip}
          style={{ left: hover.clientX + 12, top: hover.clientY + 12 }}
          role="tooltip"
        >
          <div className={styles.tooltip_title}>{tooltip.title}</div>
          <div>{tooltip.detail}</div>
        </div>
      ) : null}
    </div>
  )
}
