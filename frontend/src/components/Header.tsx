import { useEffect, useRef, useState } from "react";
import { copy } from "../content/copy";
import { categoryLabel } from "../content/copy";
import { formatStamp } from "../utils/format";
import type { CategoryId, Conversation, Language } from "../types/chat";
import { IconMessages, IconPlus } from "./Icons";
import { LanguageSelector } from "./LanguageSelector";
import styles from "./Header.module.css";

export type ThemeMode = "light" | "dark";

interface HeaderProps {
  language: Language;
  category: CategoryId;
  conversations: Conversation[];
  activeId: string | null;
  theme: ThemeMode;
  onLanguageChange: (language: Language) => void;
  onSelectConversation: (id: string) => void;
  onThemeToggle: () => void;
  onHome: () => void;
  onNewConversation: () => void;
  onOpenProfile: () => void;
}

export function Header({
  language, category, conversations, activeId, theme,
  onLanguageChange, onSelectConversation, onThemeToggle, onHome, onNewConversation, onOpenProfile,
}: HeaderProps) {
  const text = copy[language];
  const [quickOpen, setQuickOpen] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const quickRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!quickOpen) return;
    const closeOnOutside = (event: PointerEvent) => {
      if (event.target instanceof Node && !quickRef.current?.contains(event.target)) setQuickOpen(false);
    };
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") setQuickOpen(false);
    };
    document.addEventListener("pointerdown", closeOnOutside);
    document.addEventListener("keydown", closeOnEscape);
    return () => {
      document.removeEventListener("pointerdown", closeOnOutside);
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, [quickOpen]);

  const closeAnd = (action: () => void) => () => {
    setQuickOpen(false);
    setHistoryOpen(false);
    action();
  };

  return (
    <header className={styles.header}>
      <div className={styles.brand}>
        <svg className={styles.mark} viewBox="0 0 44 44" aria-hidden="true">
          <rect width="44" height="44" rx="12" fill="#351239" />
          <text x="22" y="27" textAnchor="middle" fontFamily="Segoe UI, Nirmala UI, sans-serif" fontSize="18" fontWeight="700" fill="#FFFFFF">D</text>
          <rect x="12" y="32" width="20" height="3" rx="1.5" fill="#F36C21" />
        </svg>
        <div className={styles.brandText}>
          <h1 className={styles.title} translate="no">DHARA</h1>
          <p className={styles.subtitle}>{text.subtitle}</p>
          <p className={styles.description}>{text.description}</p>
        </div>
      </div>
      <nav className={styles.nav} aria-label={text.navigation}>
        <LanguageSelector language={language} onChange={onLanguageChange} />
        <div className={styles.quickWrap} ref={quickRef}>
          <button
            type="button"
            className={styles.quickButton}
            aria-label={text.quickActions}
            aria-haspopup="true"
            aria-expanded={quickOpen}
            onClick={() => setQuickOpen((open) => !open)}
          >
            <span className={styles.quickGlyph} aria-hidden="true">☰</span>
          </button>
          {quickOpen ? (
            <div className={styles.quickMenu}>
              <p className={styles.menuCaption}>{text.yourDhara}</p>
              <button className={styles.menuItem} type="button" onClick={closeAnd(onOpenProfile)}><span aria-hidden="true">◉</span>{text.profile}</button>
              <button className={`${styles.menuItem} ${historyOpen ? styles.menuSelected : ""}`} type="button" aria-expanded={historyOpen} onClick={() => setHistoryOpen((open) => !open)}><IconMessages className={styles.menuIcon} />{text.conversationHistory}<span className={styles.menuChevron}>{historyOpen ? "⌃" : "›"}</span></button>
              {historyOpen ? (
                <div className={styles.historyPanel}>
                  <p className={styles.historyNote}>{text.historyNote}</p>
                  {conversations.length === 0 ? <p className={styles.emptyHistory}>{text.emptyHistory}</p> : (
                    <ul className={styles.historyList}>
                      {[...conversations].sort((a, b) => b.updatedAt.localeCompare(a.updatedAt)).map((conversation) => (
                        <li key={conversation.id}>
                          <button
                            type="button"
                            className={`${styles.historyItem} ${activeId === conversation.id ? styles.historyActive : ""}`}
                            aria-current={activeId === conversation.id ? "true" : undefined}
                            onClick={closeAnd(() => onSelectConversation(conversation.id))}
                          >
                            <span>{conversation.title}</span><time dateTime={conversation.updatedAt}>{formatStamp(conversation.updatedAt, language)}</time>
                          </button>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              ) : null}
              <button className={styles.menuItem} type="button" onClick={onThemeToggle}><span aria-hidden="true">{theme === "light" ? "☾" : "☀"}</span>{theme === "light" ? text.darkMode : text.lightMode}<span className={styles.menuMeta}>{theme === "light" ? text.off : text.on}</span></button>
              <button className={styles.menuItem} type="button" onClick={closeAnd(onHome)}><span aria-hidden="true">⌂</span>{text.home}</button>
              <button className={`${styles.menuItem} ${styles.newConversation}`} type="button" onClick={closeAnd(onNewConversation)}><IconPlus className={styles.menuIcon} />{text.newConversation}</button>
              <span className={styles.scopeHint}>{text.currentScope}: {categoryLabel(category, language)}</span>
            </div>
          ) : null}
        </div>
      </nav>
    </header>
  );
}
