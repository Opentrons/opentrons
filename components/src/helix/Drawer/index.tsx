import type { ReactNode } from "react";
import styles from "./drawer.module.css";
interface DrawerProps {
  children: ReactNode;
}
import { Icon } from "../../helix";

import { useEffect, useRef, useState } from "react";

interface DrawerProps {
  // header part
  header: ReactNode | string;
  // modal content - all spacing should be handled by content itself
  children: ReactNode;
  // modal title
  "aria-labelledby": string;
  // function to close modal
  onClose: () => void;
  // aria-label for close modal
  "aria-label": string;
  // default width
  defaultWidth?: number;
  // default height
  defaultHeight?: number;
}

export function Drawer({
  header,
  children,
  "aria-labelledby": ariaLabelledby,
  onClose,
  "aria-label": ariaLabel,
  defaultWidth = 400,
  defaultHeight = 400,
}: DrawerProps): ReactNode {
  const modalRef = useRef<HTMLDivElement>(null);

  const [rect, setRect] = useState({
    subLeft: 100,
    subTop: 100,
    width: defaultWidth,
    height: defaultHeight,
  });
  // to avoid memory leaking
  const dragCleanupRef = useRef<(() => void) | null>(null);

  useEffect(() => {
    if (modalRef.current != null) {
      modalRef.current.focus();

      const initialLeft = Math.max(0, (window.innerWidth - defaultWidth) / 2);
      const initialTop = Math.max(0, (window.innerHeight - defaultHeight) / 2);
      setRect((prev) => ({
        ...prev,
        subLeft: initialLeft,
        subTop: initialTop,
      }));
    }
    return () => {
      if (dragCleanupRef.current != null) {
        dragCleanupRef.current();
      }
    };
  }, [defaultWidth, defaultHeight]);

  return (
    <div
      ref={modalRef}
      className={styles.modal_root}
      style={{
        left: `${rect.subLeft}px`,
        top: `${rect.subTop}px`,
        width: `${rect.width}px`,
        height: `${rect.height}px`,
      }}
      tabIndex={-1}
      role="dialog"
      aria-modal="false"
      aria-labelledby={ariaLabelledby}
    >
      <div className={styles.modal_header} tabIndex={0}>
        <div className={styles.header_title}>{header}</div>
        <button
          className={styles.close_button}
          onClick={onClose}
          aria-label={ariaLabel}
        >
          <Icon name="close" size="1.75rem" />
        </button>
      </div>

      <div className={styles.modal_content}>{children}</div>

      <div className={`${styles.resizer} ${styles.resizer_r}`} />
      <div className={`${styles.resizer} ${styles.resizer_l}`} />
      <div className={`${styles.resizer} ${styles.resizer_b}`} />
      <div className={`${styles.resizer} ${styles.resizer_bl}`} />
      <div className={`${styles.resizer} ${styles.resizer_br}`} />
    </div>
  );
}
