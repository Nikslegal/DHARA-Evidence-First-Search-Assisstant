import { useEffect, useRef, useState } from "react";
import { copy } from "../content/copy";
import { faqLabel } from "../content/copy";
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
  onRetry: (messageId: string) => void;
}

export function ChatWindow({ language, messages, sending, category, onCategoryChange, onSuggest, onRetry }: ChatWindowProps) {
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
              <span className={styles.eyebrow}>AU BANK · {text.publicInfo}</span>
              <h2 className={styles.heading}>{text.greeting}</h2>
              <p className={styles.greetingSubtitle}>{text.greetingSubtitle}</p>
              <p className={styles.support}>{text.welcomeSupport}</p>
            </div>
            <section className={styles.topicSection} aria-label={text.chooseTopic}>
              <CategorySelector value={category} onChange={onCategoryChange} language={language} />
            </section>
            <section className={styles.faqSection} aria-labelledby="faq-heading">
              <div className={styles.sectionTitleRow}>
                <div>
                  <h3 className={styles.sectionHeading} id="faq-heading">{text.faqHeading}</h3>
                  <p className={styles.sectionSubheading}>{text.faqSubheading}</p>
                </div>
                <span className={faqsAreDemo ? styles.demoBadge : styles.liveBadge}>
                  {faqsAreDemo ? text.demoQuestions : text.customerQuestions}
                </span>
              </div>
              {faqsAreDemo ? (
                <p className={styles.demoNote}>{text.demoNote}</p>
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
                    <span>{faqLabel(faq.question, language)}</span>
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
              <span>{text.topic}</span>
              <select value={category} onChange={(event) => onCategoryChange(event.target.value as CategoryId)} aria-label={text.changeTopic}>
                {categories.map((item) => <option key={item.id} value={item.id}>{text.categories[item.id]}</option>)}
              </select>
            </label>
            {messages.map((message) => (
              <ChatMessage key={message.id} message={message} language={language} onRetry={onRetry} />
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
