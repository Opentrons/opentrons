import { useEffect, useState } from "react";
import { Trans, useTranslation } from "react-i18next";
import { useNavigate } from "react-router-dom";
import { css } from "styled-components";

import { getProtocol } from "@opentrons/api-client";
import {
  ALIGN_CENTER,
  ALIGN_END,
  BORDERS,
  Chip,
  COLORS,
  DIRECTION_COLUMN,
  Flex,
  Icon,
  NO_WRAP,
  OVERFLOW_WRAP_ANYWHERE,
  OVERFLOW_WRAP_BREAK_WORD,
  SPACING,
  StyledText,
  TYPOGRAPHY,
  useLongPress,
} from "@opentrons/components";
import {
  isDocumentedMutationError,
  useDeleteProtocolMutation,
  useDeleteRunMutation,
  useHost,
} from "@opentrons/react-api-client";

import { SmallButton } from "/app/components/ODD/buttons";
import { useLinkedDocumentationState } from "/app/local-resources/access-control/useLinkedDocumentationState";
import { useUpdatedLastRunTime } from "/app/pages/ODD/ProtocolDashboard/hooks";
import { formatTimeWithUtcLabel } from "/app/resources/runs";

import { LongPressModal } from "../../../pages/ODD/ProtocolDashboard/LongPressModal";
import { OddModal } from "../modals/OddModal";

import type { Dispatch, ReactNode, SetStateAction } from "react";
import type { UseLongPressResult } from "@opentrons/components";
import type { ProtocolResource } from "@opentrons/shared-data";
import type { OddModalHeaderBaseProps } from "../modals/OddModal/types";

interface ProtocolCardProps {
  protocol: ProtocolResource;
  longPress?: Dispatch<SetStateAction<boolean>>;
  setShowDeleteConfirmationModal: (
    showDeleteConfirmationModal: boolean,
  ) => void;
  setTargetProtocolId: (targetProtocolId: string) => void;
  lastRun?: string;
  setIsRequiredCSV: (isRequiredCSV: boolean) => void;
}

export function ProtocolCard(props: ProtocolCardProps): ReactNode {
  const {
    protocol,
    lastRun,
    longPress,
    setShowDeleteConfirmationModal,
    setTargetProtocolId,
    setIsRequiredCSV,
  } = props;
  const navigate = useNavigate();
  const [showIcon, setShowIcon] = useState<boolean>(false);
  const [showFailedAnalysisModal, setShowFailedAnalysisModal] =
    useState<boolean>(false);
  const { t, i18n } = useTranslation(["protocol_info", "branded"]);
  const protocolName = protocol.metadata.protocolName ?? protocol.files[0].name;
  const longpress = useLongPress();
  const host = useHost();
  const { documentationState } = useLinkedDocumentationState(
    ["delete_protocol", "delete_runs"],
    protocol.id,
  );
  const { deleteProtocol } = useDeleteProtocolMutation(documentationState);
  const { deleteRun } = useDeleteRunMutation(documentationState);
  const updatedLastRun = useUpdatedLastRunTime(lastRun);

  const { analysisSummaries } = protocol;
  const mostRecentSuccessfulAnalysis = analysisSummaries.findLast(
    (summary) => summary.status === "completed" && summary.result === "ok",
  );
  const mostRecentAnalysis = analysisSummaries.find(
    (summary) => summary.status === "completed",
  );

  const analysisForProtocolCard =
    mostRecentSuccessfulAnalysis == null
      ? mostRecentAnalysis
      : mostRecentSuccessfulAnalysis;
  const isFailedAnalysis =
    (analysisForProtocolCard != null &&
      "result" in analysisForProtocolCard &&
      (analysisForProtocolCard.result === "error" ||
        analysisForProtocolCard.result === "not-ok")) ??
    false;

  // ToDo (kk:06/25/2024) remove ff when we are ready for freezing the code
  const isRequiredCSV =
    analysisForProtocolCard?.result === "parameter-value-required";

  const isPendingAnalysis = analysisForProtocolCard == null;

  const handleProtocolClick = (
    longpress: UseLongPressResult,
    protocolId: string,
  ): void => {
    if (isFailedAnalysis) {
      setShowFailedAnalysisModal(true);
    } else if (!longpress.isLongPressed) {
      navigate(`/protocols/${protocolId}`);
    }
  };

  useEffect(() => {
    if (longpress.isLongPressed) {
      longPress?.(true);
      setTargetProtocolId(protocol.id);
      setIsRequiredCSV(isRequiredCSV);
    }
  }, [
    longpress.isLongPressed,
    longPress,
    protocol.id,
    setTargetProtocolId,
    isRequiredCSV,
    setIsRequiredCSV,
  ]);

  const failedAnalysisHeader: OddModalHeaderBaseProps = {
    title: i18n.format(t("protocol_analysis_failed"), "capitalize"),
    hasExitIcon: true,
    onClick: () => {
      setShowFailedAnalysisModal(false);
    },
  };

  const handleDeleteProtocol = (): void => {
    if (host != null && protocol.id != null) {
      setShowIcon(true);
      getProtocol(host, protocol.id)
        .then(
          (response) =>
            response.data.links?.referencingRuns.map(({ id }) => id) ?? [],
        )
        .then((referencingRunIds) => {
          return Promise.all(
            referencingRunIds?.map((runId) => deleteRun({ runId })),
          );
        })
        .then(() => {
          return deleteProtocol(protocol.id);
        })
        .then(() => {
          setShowIcon(false);
        })
        .catch((e: Error) => {
          if (isDocumentedMutationError(e)) {
            setShowIcon(false);
            return;
          }
          console.error(`error deleting resources: ${e.message}`);
        });
    } else {
      console.error(
        "could not delete resources because the robot host is unknown",
      );
    }
  };

  let pushedBackgroundColor = "COLORS.grey50";
  if (isFailedAnalysis) {
    pushedBackgroundColor = COLORS.red40;
  } else if (isRequiredCSV) {
    pushedBackgroundColor = COLORS.yellow40;
  }

  const PUSHED_STATE_STYLE = css`
    &:active {
      background-color: ${longpress.isLongPressed ? "" : pushedBackgroundColor};
    }
  `;

  let protocolCardBackgroundColor = COLORS.grey35;
  if (isFailedAnalysis) protocolCardBackgroundColor = COLORS.red35;
  if (isRequiredCSV) protocolCardBackgroundColor = COLORS.yellow35;

  const textWrap = (updatedLastRun: string): string => {
    return updatedLastRun === "less than a minute ago" ? "normal" : "nowrap";
  };

  return (
    <Flex
      alignItems={isFailedAnalysis || isRequiredCSV ? ALIGN_END : ALIGN_CENTER}
      backgroundColor={protocolCardBackgroundColor}
      borderRadius={BORDERS.borderRadius16}
      marginBottom={SPACING.spacing8}
      gridGap={SPACING.spacing48}
      onClick={() => {
        handleProtocolClick(longpress, protocol.id);
      }}
      padding={SPACING.spacing24}
      ref={longpress.ref}
      css={PUSHED_STATE_STYLE}
      data-testid="protocol_card"
    >
      {isPendingAnalysis ? (
        <Icon
          name="ot-spinner"
          aria-label="Protocol is loading"
          spin
          size="2rem"
          marginTop="-1.5rem"
          marginBottom="-1.5rem"
          opacity={0.7}
        />
      ) : null}
      <Flex
        width="28.9375rem"
        overflowWrap={OVERFLOW_WRAP_ANYWHERE}
        flexDirection={DIRECTION_COLUMN}
        gridGap={SPACING.spacing8}
      >
        {isFailedAnalysis ? (
          <Chip
            type="error"
            text={i18n.format(t("failed_analysis"), "capitalize")}
            variant="ghost"
          />
        ) : null}
        {isRequiredCSV ? (
          <Chip type="warning" text={t("requires_csv")} variant="ghost" />
        ) : null}
        <StyledText
          forwardedAs="p"
          fontWeight={TYPOGRAPHY.fontWeightSemiBold}
          opacity={isPendingAnalysis ? 0.7 : 1}
        >
          {protocolName}
        </StyledText>
      </Flex>
      <Flex width="9.25rem">
        <StyledText
          forwardedAs="p"
          color={COLORS.grey60}
          whiteSpace={textWrap(updatedLastRun)}
        >
          {updatedLastRun}
        </StyledText>
      </Flex>
      <Flex width="12.5rem" whiteSpace={NO_WRAP}>
        <StyledText forwardedAs="p" color={COLORS.grey60}>
          {formatTimeWithUtcLabel(protocol.createdAt)}
        </StyledText>
        {longpress.isLongPressed && !isFailedAnalysis && (
          <LongPressModal
            longpress={longpress}
            protocolId={protocol.id}
            setTargetProtocolId={setTargetProtocolId}
            setShowDeleteConfirmationModal={setShowDeleteConfirmationModal}
          />
        )}
        {(showFailedAnalysisModal ||
          (isFailedAnalysis && longpress.isLongPressed)) && (
          <OddModal
            header={failedAnalysisHeader}
            onOutsideClick={() => {
              setShowFailedAnalysisModal(false);
            }}
          >
            <Flex
              flexDirection={DIRECTION_COLUMN}
              gridGap={SPACING.spacing32}
              width="100%"
            >
              <Flex
                flexDirection={DIRECTION_COLUMN}
                gridGap={SPACING.spacing8}
                maxWidth="100%"
                whiteSpace="break-spaces"
              >
                <Trans
                  t={t}
                  i18nKey={t("error_analyzing", { protocolName })}
                  components={{
                    block: (
                      <StyledText
                        forwardedAs="p"
                        css={css`
                          display: -webkit-box;
                          -webkit-box-orient: vertical;
                          -webkit-line-clamp: 3;
                          overflow: hidden;
                          overflow-wrap: ${OVERFLOW_WRAP_BREAK_WORD};
                          height: max-content;
                        `}
                      />
                    ),
                    bold: <strong />,
                  }}
                />

                <StyledText forwardedAs="p">
                  {t("branded:delete_protocol_from_app")}
                </StyledText>
              </Flex>
              <SmallButton
                onClick={handleDeleteProtocol}
                buttonText={t("delete_protocol")}
                buttonType="alert"
                iconPlacement={showIcon ? "startIcon" : undefined}
                iconName={showIcon ? "ot-spinner" : undefined}
                disabled={showIcon}
              />
            </Flex>
          </OddModal>
        )}
      </Flex>
    </Flex>
  );
}
