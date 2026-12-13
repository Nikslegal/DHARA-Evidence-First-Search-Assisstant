import { useEffect, useState } from "react";
import { ChatInput } from "../components/ChatInput";
import { ChatWindow } from "../components/ChatWindow";
import { Header, type ThemeMode } from "../components/Header";
import { IconClose } from "../components/Icons";
import { copy } from "../content/copy";
import { categoryLabel } from "../content/faqs";
import { useChat } from "../hooks/useChat";
import styles from "./ChatPage.module.css";

function readTheme(): ThemeMode {
  try {
    return localStorage.getItem("dhara.theme.v1") === "dark" ? "dark" : "light";
  } catch {
    return "light";
  }
}

export function ChatPage() {
  const {
    language, setLanguage, conversations, activeId, activeMessages, category, setCategory,
    sending, sendMessage, startNewConversation, selectConversation,
  } = useChat();
  const text = copy[language];
  const [focusSignal, setFocusSignal] = useState(0);
  const [theme, setTheme] = useState<ThemeMode>(readTheme);
  const [profileOpen, setProfileOpen] = useState(false);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    document.documentElement.style.colorScheme = theme;
    try { localStorage.setItem("dhara.theme.v1", theme); } catch { /* storage may be unavailable */ }
  }, [theme]);

  useEffect(() => {
    if (!profileOpen) return;
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") setProfileOpen(false); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [profileOpen]);

  function focusComposer() {
    setFocusSignal((current) => current + 1);
  }

  function handleFaq(question: string, faqCategory: typeof category) {
    setCategory(faqCategory);
    void sendMessage(question, faqCategory);
  }

  return (
    <div className={styles.shell}>
      <div className={styles.accent} />
      <Header
        language={language}
        category={category}
        conversations={conversations}
        activeId={activeId}
        theme={theme}
        onLanguageChange={setLanguage}
        onSelectConversation={(id) => { selectConversation(id); focusComposer(); }}
        onThemeToggle={() => setTheme((current) => current === "light" ? "dark" : "light")}
        onHome={() => { startNewConversation("all"); focusComposer(); }}
        onNewConversation={() => { startNewConversation(); focusComposer(); }}
        onOpenProfile={() => setProfileOpen(true)}
      />
      <main className={styles.body}>
        <section className={styles.column} aria-label="DHARA chat">
          <ChatWindow
            language={language}
            messages={activeMessages}
            sending={sending}
            category={category}
            onCategoryChange={setCategory}
            onSuggest={handleFaq}
          />
          <ChatInput
            language={language}
            disabled={sending}
            focusSignal={focusSignal}
            onSend={(message) => { void sendMessage(message, category); }}
          />
        </section>
      </main>
      {profileOpen ? (
        <div className={styles.profileBackdrop} onMouseDown={(event) => { if (event.target === event.currentTarget) setProfileOpen(false); }}>
          <section className={styles.profileCard} role="dialog" aria-modal="true" aria-labelledby="profile-title">
            <button className={styles.profileClose} type="button" aria-label={text.closeHistory} onClick={() => setProfileOpen(false)}><IconClose className={styles.closeIcon} /></button>
            <div className={styles.profileAvatar} aria-hidden="true">D</div>
            <p className={styles.profileEyebrow}>YOUR DHARA</p>
            <h2 id="profile-title" className={styles.profileTitle}>Your Profile</h2>
            <p className={styles.profileBody}>Your DHARA preferences are kept in this browser. Sign-in and personal banking profile services are not connected.</p>
            <dl className={styles.profileDetails}>
              <div><dt>Language</dt><dd>{language === "hi" ? "हिन्दी" : "English"}</dd></div>
              <div><dt>Appearance</dt><dd>{theme === "light" ? "Light mode" : "Dark mode"}</dd></div>
              <div><dt>Current topic</dt><dd>{categoryLabel(category)}</dd></div>
            </dl>
            <button className={styles.profileDone} type="button" onClick={() => setProfileOpen(false)}>Done</button>
          </section>
        </div>
      ) : null}
    </div>
  );
}
