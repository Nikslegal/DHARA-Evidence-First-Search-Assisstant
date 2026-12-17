export type Language = "en" | "hi";
export type AnswerLanguage = "auto" | "english" | "hindi" | "hinglish";
export type SpeechLocale = "en-IN" | "hi-IN";
export type CategoryId =
  | "all"
  | "accounts"
  | "loans"
  | "cards"
  | "digital"
  | "wealth"
  | "help"
  | "insights";

export type VerificationOutcome = "verified" | "partial" | "abstained" | "verification_failed";

export interface CitationEvidence {
  citationId: string;
  title?: string;
  url: string;
  excerpts: string[];
}

export interface Message {
  id: string;
  role: "user" | "assistant";
  text: string;
  createdAt: string;
  outcome?: VerificationOutcome;
  citations?: CitationEvidence[];
}

export interface Conversation {
  id: string;
  title: string;
  updatedAt: string;
  messages: Message[];
  category?: CategoryId;
}

export interface ChatRequest {
  message: string;
  answerLanguage: AnswerLanguage;
  conversationId: string;
  category: CategoryId;
}

export interface FaqItem {
  question: string;
  category: Exclude<CategoryId, "all">;
}

export interface AssistantReply {
  outcome: VerificationOutcome;
  text: string;
  citations: CitationEvidence[];
}
