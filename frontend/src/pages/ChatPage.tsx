import { useEffect, useState } from "react";
import { ChatInput } from "../components/ChatInput";
import { ChatWindow } from "../components/ChatWindow";
import { Header, type ThemeMode } from "../components/Header";
import { IconClose } from "../components/Icons";
import { categoryLabel, copy, faqLabel } from "../content/copy";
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
    sending, sendMessage, cancelRequest, startNewConversation, selectConversation,
    retryLastMessage,
    answerLanguage, setAnswerLanguage,
    apiError,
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
    void sendMessage(faqLabel(question, language), faqCategory);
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
        <section className={styles.column} aria-label={text.chatLabel}>
          <ChatWindow
            language={language}
            messages={activeMessages}
            sending={sending}
            category={category}
            onCategoryChange={setCategory}
            onSuggest={handleFaq}
          />
          {apiError ? (
            <div className={styles.apiError} role="alert">
              <span>{text.connectionError}</span>
              <button type="button" onClick={retryLastMessage}>{text.retryAction}</button>
            </div>
          ) : null}
          <ChatInput
            language={language}
            answerLanguage={answerLanguage}
            onAnswerLanguageChange={setAnswerLanguage}
            disabled={sending}
            focusSignal={focusSignal}
            onSend={(message) => { void sendMessage(message, category); }}
            onCancel={cancelRequest}
          />
        </section>
      </main>
      {profileOpen ? (
        <div className={styles.profileBackdrop} onMouseDown={(event) => { if (event.target === event.currentTarget) setProfileOpen(false); }}>
          <section className={styles.profileCard} role="dialog" aria-modal="true" aria-labelledby="profile-title">
            <button className={styles.profileClose} type="button" aria-label={text.closeHistory} onClick={() => setProfileOpen(false)}><IconClose className={styles.closeIcon} /></button>
            <div className={styles.profileAvatar} aria-hidden="true">D</div>
            <p className={styles.profileEyebrow}>{text.yourDhara}</p>
            <h2 id="profile-title" className={styles.profileTitle}>{text.profile}</h2>
            <p className={styles.profileBody}>{text.profileBody}</p>
            <dl className={styles.profileDetails}>
              <div><dt>{text.languageName}</dt><dd>{language === "hi" ? text.hindi : text.english}</dd></div>
              <div><dt>{text.appearance}</dt><dd>{theme === "light" ? text.lightMode : text.darkMode}</dd></div>
              <div><dt>{text.currentTopic}</dt><dd>{categoryLabel(category, language)}</dd></div>
            </dl>
            <button className={styles.profileDone} type="button" onClick={() => setProfileOpen(false)}>{text.done}</button>
          </section>
        </div>
      ) : null}
    </div>
  );
}
