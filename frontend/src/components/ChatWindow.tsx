import { useEffect, useRef, useState } from "react";
import { copy } from "../content/copy";
import type { CategoryId, FaqItem, Language, Message } from "../types/chat";
import { categories, demoFaqs } from "../content/faqs";
import { requestFaqs } from "../services/chatApi";
import { ChatMessage } from "./ChatMessage";
import { CategorySelector } from "./CategorySelector";
import styles from "./ChatWindow.module.css";

interface ChatWindowProps {
  language: Language;
  messages: Message[];
  sending: boolean;
  category: CategoryId;
  onCategoryChange: (category: CategoryId) => void;
  onSuggest: (question: string, category: CategoryId) => void;
}

export function ChatWindow({ language, messages, sending, category, onCategoryChange, onSuggest }: ChatWindowProps) {
  const text = copy[language];
  const scrollerRef = useRef<HTMLDivElement>(null);
  const isWelcome = messages.length === 0;
  const [faqItems, setFaqItems] = useState<FaqItem[]>(demoFaqs);
  const [faqsAreDemo, setFaqsAreDemo] = useState(true);

  useEffect(() => {
    let current = true;
    const refresh = async () => {
      const result = await requestFaqs(language, "all");
      if (!current) return;
      setFaqItems(result.items);
      setFaqsAreDemo(result.demo);
    };
    void refresh();
    const timer = window.setInterval(() => void refresh(), 5 * 60 * 1000);
    return () => {
      current = false;
      window.clearInterval(timer);
    };
  }, [language, isWelcome]);

  useEffect(() => {
    const scroller = scrollerRef.current;
    if (!scroller) return;
    if (messages.length === 0 && !sending) {
      scroller.scrollTop = 0;
      return;
    }
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    scroller.scrollTo({ top: scroller.scrollHeight, behavior: reduce ? "auto" : "smooth" });
  }, [messages, sending]);

  return (
    <div className={styles.window} ref={scrollerRef}>
      <div className={styles.inner}>
        {messages.length === 0 ? (
          <div className={styles.welcome}>
            <div className={styles.welcomeIntro}>
              <span className={styles.eyebrow}>AU BANK · PUBLIC INFORMATION</span>
              <h2 className={styles.heading}>Namaste! I&apos;m DHARA.</h2>
              <p className={styles.greetingSubtitle}>What would you like to know about AU Bank today?</p>
              <p className={styles.support}>Find the answer. See the evidence. Take the right next step.</p>
            </div>
            <section className={styles.topicSection} aria-label="Choose a banking topic">
              <CategorySelector value={category} onChange={onCategoryChange} />
            </section>
            <section className={styles.faqSection} aria-labelledby="faq-heading">
              <div className={styles.sectionTitleRow}>
                <div>
                  <h3 className={styles.sectionHeading} id="faq-heading">Frequently Asked Questions</h3>
                  <p className={styles.sectionSubheading}>A few questions to help you get started</p>
                </div>
                <span className={faqsAreDemo ? styles.demoBadge : styles.liveBadge}>
                  {faqsAreDemo ? "DEMO QUESTIONS" : "CUSTOMER QUESTIONS"}
                </span>
              </div>
              {faqsAreDemo ? (
                <p className={styles.demoNote}>Sample prompts only · customer query frequency data is not connected yet.</p>
              ) : null}
              <div className={styles.faqList}>
                {faqItems.slice(0, 5).map((faq) => (
                  <button
                    key={faq.question}
                    className={styles.question}
                    type="button"
                    disabled={sending}
                    onClick={() => onSuggest(faq.question, faq.category)}
                  >
                    <span>{faq.question}</span>
                    <span className={styles.questionArrow} aria-hidden="true">↗</span>
                  </button>
                ))}
              </div>
            </section>
            <p className={styles.note}>{text.welcomeNote}</p>
          </div>
        ) : (
          <div className={styles.thread} role="log" aria-live="polite" aria-busy={sending} aria-label={text.messageListLabel}>
            <label className={styles.activeScope}>
              <span>TOPIC</span>
              <select value={category} onChange={(event) => onCategoryChange(event.target.value as CategoryId)} aria-label="Change chat topic">
                {categories.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
              </select>
            </label>
            {messages.map((message) => (
              <ChatMessage key={message.id} message={message} language={language} />
            ))}
            {sending ? (
              <div className={styles.typing}>
                <span className={styles.typingName} translate="no">
                  DHARA
                </span>
                <div className={styles.dots} aria-hidden="true">
                  <span />
                  <span />
                  <span />
                </div>
                <span className="sr-only">{text.preparing}</span>
              </div>
            ) : null}
          </div>
        )}
      </div>
    </div>
  );
}
