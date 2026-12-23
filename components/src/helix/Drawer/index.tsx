import { createContext, useContext, useEffect, useId } from "react";
import { createPortal } from "react-dom";

import { Icon } from "../icons";
import styles from "./drawer.module.css";

import type { ReactNode } from "react";

interface DrawerContextValue {
  onClose: () => void;
  titleId: string;
}

const DrawerContext = createContext<DrawerContextValue | null>(null);

const useDrawerContext = (): DrawerContextValue => {
  const ctx = useContext(DrawerContext);
  if (!ctx) {
    throw new Error("Drawer subcomponents must be used within <Drawer>");
  }
  return ctx;
};

interface DrawerProps {
  isOpen: boolean;
  onClose: () => void;
  children: ReactNode;
  // An option to show overlay and the default value is false
  modal?: boolean;
}

const DrawerRoot = ({
  isOpen,
  onClose,
  children,
  modal = false,
}: DrawerProps): ReactNode => {
  const titleId = useId();

  useEffect(() => {
    if (!isOpen) return;
    const handleKeyDown = (e: KeyboardEvent): void => {
      if (e.key === "Escape") onClose();
    };
    const prevOverflow = document.body.style.overflow;
    if (modal) {
      document.body.style.overflow = "hidden";
    }
    window.addEventListener("keydown", handleKeyDown);

    return () => {
      if (modal) {
        document.body.style.overflow = prevOverflow;
      }
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [isOpen, onClose, modal]);

  return createPortal(
    <DrawerContext.Provider value={{ onClose, titleId }}>
      {modal ? (
        <div
          className={styles.overlay}
          data-open={isOpen}
          onClick={onClose}
          aria-hidden="true"
        />
      ) : null}
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-hidden={!isOpen}
        data-open={isOpen}
        className={styles.panel}
      >
        {children}
      </div>
    </DrawerContext.Provider>,
    document.body,
  );
};

const Header = ({ children }: { children: ReactNode }): ReactNode => {
  const { onClose } = useDrawerContext();
  return (
    <header className={styles.header}>
      <div className={styles.header_content}>{children}</div>
      <button
        type="button"
        className={styles.close_button}
        onClick={onClose}
        aria-label="Close"
      >
        <Icon name="close" size="1.5rem" />
      </button>
    </header>
  );
};

const Title = ({ children }: { children: ReactNode }): ReactNode => {
  const { titleId } = useDrawerContext();
  return (
    <h2 id={titleId} className={styles.title}>
      {children}
    </h2>
  );
};

const Subtitle = ({ children }: { children: ReactNode }): ReactNode => (
  <p className={styles.subtitle}>{children}</p>
);

const Body = ({ children }: { children: ReactNode }): ReactNode => (
  <div className={styles.body}>{children}</div>
);

const Footer = ({ children }: { children: ReactNode }): ReactNode => (
  <footer className={styles.footer}>{children}</footer>
);

export const Drawer = Object.assign(DrawerRoot, {
  Header,
  Title,
  Subtitle,
  Body,
  Footer,
});
