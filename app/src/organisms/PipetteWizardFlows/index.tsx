import { useEffect, useMemo, useState } from 'react'
import { createPortal } from 'react-dom'
import { useTranslation } from 'react-i18next'
import { useSelector } from 'react-redux'
import NiceModal, { useModal } from '@ebay/nice-modal-react'

import { RUN_STATUS_FAILED } from '@opentrons/api-client'
import {
  ALIGN_CENTER,
  ALIGN_FLEX_END,
  COLORS,
  Flex,
  JUSTIFY_FLEX_END,
  ModalShell,
  PrimaryButton,
  SPACING,
  useConditionalConfirm,
  WizardHeader,
} from '@opentrons/components'
import {
  isDocumentedMutationError,
  useDeleteMaintenanceRunMutation,
  useHost,
} from '@opentrons/react-api-client'
import {
  LEFT,
  NINETY_SIX_CHANNEL,
  RIGHT,
  WASTE_CHUTE_FIXTURES,
} from '@opentrons/shared-data'

import { getTopPortalEl } from '/app/App/portal'
import { getWizardHeaderExit } from '/app/components/adhoc/shared/wizards/getWizardHeaderExit'
import { SimpleWizardBody } from '/app/components/adhoc/shared/wizards/SimpleWizardBody'
import { SmallButton } from '/app/components/ODD/buttons'
import { useMaintenanceRunDocumentation } from '/app/local-resources/access-control/useMaintenanceRunDocumentation'
import { ApiHostProvider } from '/app/local-resources/api-host-provider/ApiHostProvider'
import {
  isMaintenanceDoorOpenError,
  isMovementError,
  isTipPresenceError,
} from '/app/local-resources/maintenance_runs/utils'
import { getIsOnDevice } from '/app/redux/config'
import { useNotifyDeckConfigurationQuery } from '/app/resources/deck_configuration'
import { useAttachedPipettesFromInstrumentsQuery } from '/app/resources/instruments'
import {
  useChainMaintenanceCommands,
  useNotifyCurrentMaintenanceRun,
} from '/app/resources/maintenance_runs'
import { useCreateTargetedMaintenanceRunMutation } from '/app/resources/runs'

import { FirmwareUpdateModal } from '../FirmwareUpdateModal'
import { AttachProbe } from './AttachProbe'
import { BeforeBeginning } from './BeforeBeginning'
import { Carriage } from './Carriage'
import { DEFAULT_CALIBRATION_SLOT, FLOWS, SECTIONS } from './constants'
import { DetachPipette } from './DetachPipette'
import { DetachProbe } from './DetachProbe'
import { ExitModal } from './ExitModal'
import { getPipetteWizardSteps } from './getPipetteWizardSteps'
import { getPipetteWizardStepsForProtocol } from './getPipetteWizardStepsForProtocol'
import { usePipetteFlowWizardHeaderText } from './hooks'
import { MountingPlate } from './MountingPlate'
import { MountPipette } from './MountPipette'
import { MovementErrorModal } from './MovementErrorModal'
import { ProbeNotAttached } from './ProbeNotAttached'
import { Results } from './Results'
import { SelectCalibrationSlot } from './SelectCalibrationSlot'
import { UnskippableModal } from './UnskippableModal'
import { startCalibrationOnClick } from './utils'

import type { ReactNode } from 'react'
import type { CommandData } from '@opentrons/api-client'
import type {
  DocumentationState,
  DocumentedAction,
} from '@opentrons/react-api-client'
import type {
  CreateCommand,
  LoadedPipette,
  PipetteMount,
} from '@opentrons/shared-data'
import type {
  CalibrationDeckSlot,
  PipetteWizardFlow,
  PipetteWizardStep,
  PipetteWizardStepProps,
  SelectablePipettes,
} from './types'

const RUN_REFETCH_INTERVAL = 5000

interface PipetteWizardFlowsProps {
  flowType: PipetteWizardFlow
  mount: PipetteMount
  selectedPipette: SelectablePipettes
  closeFlow: () => void
  onComplete?: () => void
  pipetteInfo?: LoadedPipette[]
  initialDocstate?: DocumentationState
}

type PipetteFlowsError = 'movement' | 'tip_presence' | 'door_open' | 'generic'

export const PipetteWizardFlows = (
  props: PipetteWizardFlowsProps
): JSX.Element | null => {
  const {
    flowType,
    mount,
    closeFlow,
    selectedPipette,
    onComplete,
    initialDocstate,
  } = props
  const isOnDevice = useSelector(getIsOnDevice)
  const { t } = useTranslation('pipette_wizard_flows')
  // Live data from the query
  const liveAttachedPipettes = useAttachedPipettesFromInstrumentsQuery()

  // Memoized to prevent changing flows mid detach flow
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const memoizedAttachedPipettes = useMemo(() => liveAttachedPipettes, [])
  // FIXME(2026-03-03): Supply all missing dependencies, if it's safe. If it's unsafe, explain why.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const memoizedPipetteInfo = useMemo(() => props.pipetteInfo ?? null, [])
  const isGantryEmpty = useMemo(
    () =>
      memoizedAttachedPipettes[LEFT] == null &&
      memoizedAttachedPipettes[RIGHT] == null,
    // FIXME(2026-03-03): Supply all missing dependencies, if it's safe. If it's unsafe, explain why.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    []
  )
  const [selectedSlot, setSelectedSlot] = useState<CalibrationDeckSlot>(
    DEFAULT_CALIBRATION_SLOT
  )
  const { data: deckConfig = [] } = useNotifyDeckConfigurationQuery()
  const is96Channel =
    selectedPipette === NINETY_SIX_CHANNEL ||
    memoizedAttachedPipettes[mount]?.data.channels === 96 ||
    memoizedAttachedPipettes[LEFT]?.data.channels === 96 ||
    (memoizedPipetteInfo?.some(
      pipette =>
        pipette.pipetteName === 'p1000_96' || pipette.pipetteName === 'p200_96'
    ) ??
      false)
  const isWasteChuteOnDeck = deckConfig.some(cc =>
    WASTE_CHUTE_FIXTURES.includes(cc.cutoutFixtureId)
  )
  const forceB2 = is96Channel && isWasteChuteOnDeck

  useEffect(() => {
    if (forceB2) {
      setSelectedSlot(DEFAULT_CALIBRATION_SLOT)
    }
  }, [forceB2])

  const pipetteWizardSteps = useMemo(
    () =>
      memoizedPipetteInfo == null
        ? getPipetteWizardSteps(
            flowType,
            mount,
            selectedPipette,
            isGantryEmpty,
            !forceB2
          )
        : getPipetteWizardStepsForProtocol(
            memoizedAttachedPipettes,
            memoizedPipetteInfo,
            mount,
            !forceB2
          ),
    // FIXME(2026-03-03): Supply all missing dependencies, if it's safe. If it's unsafe, explain why.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [forceB2]
  )
  const requiredPipette = memoizedPipetteInfo?.find(
    pipette => pipette.mount === mount
  )
  const host = useHost()
  const [currentStepIndex, setCurrentStepIndex] = useState<number>(0)
  const totalStepCount =
    pipetteWizardSteps != null ? pipetteWizardSteps.length - 1 : 0
  const currentStep = pipetteWizardSteps?.[currentStepIndex] ?? null
  const [isFetchingPipettes, setIsFetchingPipettes] = useState<boolean>(false)
  const hasCalData =
    memoizedAttachedPipettes[mount]?.data.calibratedOffset?.last_modified !=
    null
  const wizardTitle = usePipetteFlowWizardHeaderText({
    flowType,
    mount,
    selectedPipette,
    hasCalData,
    isGantryEmpty,
    attachedPipettes: memoizedAttachedPipettes,
    pipetteInfo: memoizedPipetteInfo,
  })
  // FIXME(2026-03-03): Supply all missing dependencies, if it's safe. If it's unsafe, explain why.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const memoizedWizardTitle = useMemo(() => wizardTitle, [])
  const [createdMaintenanceRunId, setCreatedMaintenanceRunId] = useState<
    string | null
  >(null)
  const [errorMessage, setErrorMessage] = useState<null | string>(null)
  const [isExiting, setIsExiting] = useState<boolean>(false)
  const dismissError = (): void => {
    setErrorMessage(null)
  }

  // we should start checking for run deletion only after the maintenance run is created
  // and the useCurrentRun poll has returned that created id
  const [
    monitorMaintenanceRunForDeletion,
    setMonitorMaintenanceRunForDeletion,
  ] = useState<boolean>(false)
  const isDetachPipettesAndAttach96ChFlow =
    flowType === FLOWS.ATTACH &&
    !isGantryEmpty &&
    selectedPipette === NINETY_SIX_CHANNEL

  const goBack = (): void => {
    if (currentStepIndex !== totalStepCount) {
      // The detach pipettes + attach 96ch flow is a compound flow that effectively
      // has two "checkpoints". As a user passes a checkpoint, pressing "go back"
      // should return to the most recent checkpoint.
      if (isDetachPipettesAndAttach96ChFlow) {
        if (currentStepIndex <= 2) {
          setCurrentStepIndex(0)
        } else {
          const stepIdx =
            pipetteWizardSteps?.findIndex(
              step => step.section === SECTIONS.CARRIAGE
            ) ?? 3 // Safe fallback that at least allows users to proceed.

          setCurrentStepIndex(stepIdx)
        }
      } else {
        setCurrentStepIndex(0)
      }
    }
  }

  const { data: maintenanceRunData } = useNotifyCurrentMaintenanceRun({
    refetchInterval: RUN_REFETCH_INTERVAL,
    enabled: createdMaintenanceRunId != null,
  })

  const doorOpenErrorMessage = useMemo(() => '' + t('door_is_open'), [t])
  const tipPresenceErrorMessage = useMemo(
    () => '' + t('unable_to_detect_probe'),
    [t]
  )
  const movementErrorMessage = useMemo(
    () => '' + t('pipette_attachment_error'),
    [t]
  )

  const handleCommandError = (error: Error): void => {
    if (isMaintenanceDoorOpenError(error)) {
      setErrorMessage(doorOpenErrorMessage)
    } else if (isTipPresenceError(error)) {
      setErrorMessage(tipPresenceErrorMessage)
    } else if (isMovementError(error)) {
      setErrorMessage(movementErrorMessage)
    } else {
      setErrorMessage(error.message)
    }
  }

  const errorType: PipetteFlowsError | null = useMemo(() => {
    switch (errorMessage) {
      case doorOpenErrorMessage:
        return 'door_open'
      case tipPresenceErrorMessage:
        return 'tip_presence'
      case movementErrorMessage:
        return 'movement'
      case null:
        return null
      default:
        return 'generic'
    }
  }, [
    errorMessage,
    doorOpenErrorMessage,
    tipPresenceErrorMessage,
    movementErrorMessage,
  ])

  const isFatalError =
    (errorType === null || errorType === 'generic') &&
    ((isExiting && errorMessage != null) ||
      maintenanceRunData?.data.status === RUN_STATUS_FAILED ||
      (errorMessage != null && createdMaintenanceRunId == null))

  const maintenanceRunAction: DocumentedAction = useMemo(() => {
    return {
      type: 'pipette_wizard_flow',
      mount,
      flowType,
      pipette: selectedPipette,
      pipetteInfo: memoizedAttachedPipettes[mount] ?? null,
      step: 'start',
    }
  }, [mount, flowType, selectedPipette, memoizedAttachedPipettes])

  const deleteRunAction: DocumentedAction = useMemo(() => {
    return {
      type: 'pipette_wizard_flow',
      mount,
      flowType,
      pipette: selectedPipette,
      pipetteInfo: memoizedAttachedPipettes[mount] ?? null,
      step: 'end',
    }
  }, [mount, flowType, selectedPipette, memoizedAttachedPipettes])

  const {
    commandDocState,
    deletionDocState,
    actionsToDocument,
    addActionToDocument,
  } = useMaintenanceRunDocumentation(
    maintenanceRunAction,
    closeFlow,
    initialDocstate
  )

  const { chainRunCommands, isCommandMutationLoading } =
    useChainMaintenanceCommands(
      commandDocState,
      actionsToDocument,
      addActionToDocument
    )

  const { createTargetedMaintenanceRun, isLoading: isCreateLoading } =
    useCreateTargetedMaintenanceRunMutation(
      commandDocState,
      actionsToDocument,
      {
        onSuccess: response => {
          setCreatedMaintenanceRunId(response.data.id)
        },
        onError: (error: unknown) => {
          if (isDocumentedMutationError(error)) {
            return
          }
          handleCommandError(
            error instanceof Error ? error : new Error(String(error))
          )
        },
      },
      host
    )

  // this will close the modal in case the run was deleted by the terminate
  // activity modal on the ODD
  useEffect(() => {
    if (
      createdMaintenanceRunId !== null &&
      maintenanceRunData?.data.id === createdMaintenanceRunId
    ) {
      setMonitorMaintenanceRunForDeletion(true)
    }
    if (
      maintenanceRunData?.data.id !== createdMaintenanceRunId &&
      monitorMaintenanceRunForDeletion
    ) {
      closeFlow()
    }
  }, [
    maintenanceRunData?.data.id,
    createdMaintenanceRunId,
    monitorMaintenanceRunForDeletion,
    closeFlow,
  ])

  const proceed = (): void => {
    if (!isCommandMutationLoading) {
      setCurrentStepIndex(
        currentStepIndex !== totalStepCount
          ? currentStepIndex + 1
          : currentStepIndex
      )
    }
  }
  const handleClose = (): void => {
    if (maintenanceRunData != null) {
      deleteMaintenanceRun(maintenanceRunData?.data.id)
    } else {
      onComplete?.()
      closeFlow()
    }
  }

  const { deleteMaintenanceRun, isLoading: isDeleteLoading } =
    useDeleteMaintenanceRunMutation(
      deletionDocState,
      [...actionsToDocument, deleteRunAction],
      {
        onSuccess: () => {
          onComplete?.()
          closeFlow()
        },
        onError: () => {
          setIsExiting(false)
        },
      }
    )

  const handleCleanUpAndClose = (): void => {
    setIsExiting(true)
    if (maintenanceRunData?.data.id == null) handleClose()
    else {
      chainRunCommands(
        maintenanceRunData?.data.id,
        [{ commandType: 'home' as const, params: {} }],
        false
      )
        .catch((error: Error) => {
          handleCommandError(error)
        })
        .finally(() => {
          handleClose()
        })
    }
  }

  const handleCloseWithoutHome = (): void => {
    if (maintenanceRunData?.data.id == null) {
      handleClose()
    } else {
      deleteMaintenanceRun(maintenanceRunData.data.id, {
        onSettled: () => {
          onComplete?.()
          closeFlow()
        },
      })
    }
  }
  const {
    confirm: confirmExit,
    showConfirmation: showConfirmExit,
    cancel: cancelExit,
  } = useConditionalConfirm(handleCleanUpAndClose, true)

  let chainMaintenanceRunCommands
  if (maintenanceRunData?.data.id != null) {
    chainMaintenanceRunCommands = (
      commands: CreateCommand[],
      continuePastCommandFailure: boolean
    ): Promise<CommandData[]> =>
      chainRunCommands(
        maintenanceRunData.data.id,
        commands,
        continuePastCommandFailure
      )
  }

  const maintenanceRunId =
    maintenanceRunData?.data.id != null &&
    maintenanceRunData?.data.id === createdMaintenanceRunId
      ? createdMaintenanceRunId
      : undefined

  const is96ChannelUnskippableStep =
    currentStep?.section === SECTIONS.CARRIAGE ||
    currentStep?.section === SECTIONS.MOUNTING_PLATE ||
    (selectedPipette === NINETY_SIX_CHANNEL &&
      currentStep?.section === SECTIONS.DETACH_PIPETTE)

  const exitModal = is96ChannelUnskippableStep ? (
    <UnskippableModal
      proceed={handleCleanUpAndClose}
      goBack={cancelExit}
      isOnDevice={isOnDevice}
      isRobotMoving={isCommandMutationLoading || isDeleteLoading}
    />
  ) : (
    <ExitModal
      isRobotMoving={isCommandMutationLoading || isDeleteLoading}
      goBack={cancelExit}
      proceed={handleCleanUpAndClose}
      flowType={flowType}
      isOnDevice={isOnDevice}
    />
  )

  if (currentStep == null) {
    return null
  }

  // purposefully does not include flowType and mount, as these are passed in via the currentStep
  // flowType and mount might change depending on the step within a flow
  const calibrateBaseProps: Omit<
    PipetteWizardStepProps,
    keyof PipetteWizardStep
  > = {
    chainRunCommands: chainMaintenanceRunCommands,
    isRobotMoving: isCommandMutationLoading || isDeleteLoading,
    proceed,
    maintenanceRunId,
    goBack,
    attachedPipettes: liveAttachedPipettes,
    errorMessage,
    selectedPipette,
    isOnDevice,
    handleCommandError,
    selectedSlot,
  }

  const startCalibration = startCalibrationOnClick(
    { ...calibrateBaseProps, ...currentStep },
    liveAttachedPipettes[mount]?.serialNumber ?? ''
  )

  let onExit: (() => void) | undefined
  let modalContent: JSX.Element = <div>UNASSIGNED STEP</div>
  // These flows often have custom error messaging, so this fallback modal is shown only in specific circumstances.
  if (isFatalError) {
    onExit = confirmExit
    modalContent = showConfirmExit ? (
      exitModal
    ) : (
      <SimpleWizardBody
        isSuccess={false}
        iconColor={COLORS.red50}
        header={t('shared:error_encountered')}
        subHeader={errorMessage ?? undefined}
      />
    )
  } else if (errorType === 'door_open') {
    onExit = confirmExit
    modalContent = showConfirmExit ? (
      exitModal
    ) : (
      <SimpleWizardBody
        isSuccess={false}
        iconColor={COLORS.red50}
        header={t('door_is_open')}
        subHeader={t('close_door_and_try_again')}
      >
        <Flex
          width="100%"
          justifyContent={JUSTIFY_FLEX_END}
          alignItems={Boolean(isOnDevice) ? ALIGN_CENTER : ALIGN_FLEX_END}
          gridGap={SPACING.spacing8}
        >
          {Boolean(isOnDevice) ? (
            <SmallButton buttonText={t('try_again')} onClick={dismissError} />
          ) : (
            <PrimaryButton onClick={dismissError}>
              {t('try_again')}
            </PrimaryButton>
          )}
        </Flex>
      </SimpleWizardBody>
    )
  } else if (errorType === 'tip_presence') {
    onExit = confirmExit
    modalContent = showConfirmExit ? (
      exitModal
    ) : (
      <ProbeNotAttached
        handleOnClick={() => {
          dismissError()
          startCalibration()
        }}
        dismissError={dismissError}
        isOnDevice={isOnDevice ?? false}
      />
    )
  } else if (errorType === 'movement') {
    onExit = confirmExit
    modalContent = showConfirmExit ? exitModal : <MovementErrorModal t={t} />
  } else if (errorMessage != null) {
    onExit = confirmExit
    modalContent = showConfirmExit ? (
      exitModal
    ) : (
      <SimpleWizardBody
        isSuccess={false}
        iconColor={COLORS.red50}
        header={t('shared:error_encountered')}
        subHeader={errorMessage}
      />
    )
  } else if (currentStep.section === SECTIONS.BEFORE_BEGINNING) {
    onExit = handleCleanUpAndClose
    modalContent = (
      <BeforeBeginning
        {...currentStep}
        {...calibrateBaseProps}
        attachedPipettes={memoizedAttachedPipettes}
        createMaintenanceRun={createTargetedMaintenanceRun}
        createdMaintenanceRunId={createdMaintenanceRunId}
        isCreateLoading={isCreateLoading}
        requiredPipette={requiredPipette}
        documentationState={commandDocState}
      />
    )
  } else if (currentStep.section === SECTIONS.SELECT_SLOT) {
    onExit = confirmExit
    modalContent = showConfirmExit ? (
      exitModal
    ) : calibrateBaseProps.isRobotMoving ? (
      <AttachProbe
        {...currentStep}
        {...calibrateBaseProps}
        isExiting={isExiting}
      />
    ) : (
      <SelectCalibrationSlot
        header={t('select_deck_slot')}
        selectedSlot={selectedSlot}
        setSelectedSlot={setSelectedSlot}
        proceed={startCalibration}
        isOnDevice={isOnDevice}
      />
    )
  } else if (currentStep.section === SECTIONS.ATTACH_PROBE) {
    onExit = confirmExit
    modalContent = showConfirmExit ? (
      exitModal
    ) : (
      <AttachProbe
        {...currentStep}
        {...calibrateBaseProps}
        proceed={forceB2 ? startCalibration : proceed}
        isExiting={isExiting}
        showWasteChuteWarning={forceB2}
      />
    )
  } else if (currentStep.section === SECTIONS.DETACH_PROBE) {
    onExit = confirmExit
    modalContent = showConfirmExit ? (
      exitModal
    ) : (
      <DetachProbe
        {...currentStep}
        {...calibrateBaseProps}
        proceed={errorMessage != null ? handleCleanUpAndClose : proceed}
      />
    )
  } else if (currentStep.section === SECTIONS.RESULTS) {
    onExit = confirmExit
    modalContent = showConfirmExit ? (
      exitModal
    ) : (
      <Results
        {...currentStep}
        {...calibrateBaseProps}
        handleCleanUpAndClose={handleCleanUpAndClose}
        currentStepIndex={currentStepIndex}
        totalStepCount={totalStepCount}
        isFetching={isFetchingPipettes}
        setFetching={setIsFetchingPipettes}
        hasCalData={hasCalData}
        requiredPipette={requiredPipette}
      />
    )
  } else if (currentStep.section === SECTIONS.MOUNT_PIPETTE) {
    onExit = confirmExit
    modalContent = showConfirmExit ? (
      exitModal
    ) : (
      <MountPipette
        {...currentStep}
        {...calibrateBaseProps}
        isFetching={isFetchingPipettes}
        setFetching={setIsFetchingPipettes}
      />
    )
  } else if (currentStep.section === SECTIONS.FIRMWARE_UPDATE) {
    modalContent = (
      <FirmwareUpdateModal
        proceed={proceed}
        subsystem={
          currentStep.mount === LEFT ? 'pipette_left' : 'pipette_right'
        }
        description={t('firmware_updating')}
        proceedDescription={t('firmware_up_to_date')}
        isOnDevice={isOnDevice}
        onUnauthorized={handleClose}
      />
    )
  } else if (currentStep.section === SECTIONS.DETACH_PIPETTE) {
    onExit = confirmExit
    modalContent = showConfirmExit ? (
      exitModal
    ) : (
      <DetachPipette
        {...currentStep}
        {...calibrateBaseProps}
        isFetching={isFetchingPipettes}
        setFetching={setIsFetchingPipettes}
      />
    )
  } else if (currentStep.section === SECTIONS.CARRIAGE) {
    onExit = confirmExit
    modalContent = showConfirmExit ? (
      exitModal
    ) : (
      <Carriage {...currentStep} {...calibrateBaseProps} />
    )
  } else if (currentStep.section === SECTIONS.MOUNTING_PLATE) {
    onExit = confirmExit
    modalContent = showConfirmExit ? (
      exitModal
    ) : (
      <MountingPlate {...currentStep} {...calibrateBaseProps} />
    )
  }
  const isError = isFatalError || errorMessage != null
  const idleOnExit = showConfirmExit ? handleCleanUpAndClose : onExit
  const { onExit: headerOnExit, exitDisabled } = getWizardHeaderExit({
    isError,
    isBusy:
      currentStep.section === SECTIONS.FIRMWARE_UPDATE ||
      isCommandMutationLoading ||
      isFetchingPipettes,
    onExitError: handleCloseWithoutHome,
    onExitIdle: idleOnExit ?? handleCleanUpAndClose,
  })

  const progressBarForCalError =
    currentStep.section === SECTIONS.DETACH_PROBE && errorMessage != null

  const wizardHeader = (
    <WizardHeader
      title={memoizedWizardTitle}
      currentStep={
        progressBarForCalError ? currentStepIndex : currentStepIndex + 1
      }
      totalSteps={totalStepCount + 1}
      onExit={headerOnExit}
      exitDisabled={exitDisabled}
    />
  )

  return createPortal(
    isOnDevice ? (
      <ModalShell>
        {wizardHeader}
        {modalContent}
      </ModalShell>
    ) : (
      <ModalShell
        width="47rem"
        height={
          //  changing modal height for now on BeforeBeginning 96 channel attach flow
          //  until we do design qa to normalize the modal sizes
          currentStep.section === SECTIONS.BEFORE_BEGINNING &&
          selectedPipette === NINETY_SIX_CHANNEL &&
          flowType === FLOWS.ATTACH
            ? '30rem'
            : 'auto'
        }
        header={wizardHeader}
      >
        {modalContent}
      </ModalShell>
    ),
    getTopPortalEl()
  )
}

type PipetteWizardFlowsModalProps = PipetteWizardFlowsProps & {
  robotName: string | null
}

export const handlePipetteWizardFlows = (
  props: PipetteWizardFlowsModalProps
): void => {
  NiceModal.show(NiceModalPipetteWizardFlows, props)
}

const NiceModalPipetteWizardFlows = NiceModal.create(
  (props: PipetteWizardFlowsModalProps): ReactNode => {
    const { robotName, ...pipetteWizardFlowsProps } = props
    const modal = useModal()
    const closeFlowAndModal = (): void => {
      props.closeFlow()
      modal.remove()
    }

    return (
      <ApiHostProvider robotName={robotName}>
        <PipetteWizardFlows
          {...pipetteWizardFlowsProps}
          closeFlow={closeFlowAndModal}
        />
      </ApiHostProvider>
    )
  }
)
