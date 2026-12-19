export type Language = "en" | "hi";
export type AnswerLanguage = "auto" | "english" | "hindi" | "hinglish";
export type SpeechLocale = "en-IN" | "hi-IN";
export type CategoryId = "all" | "accounts" | "loans" | "cards" | "digital" | "wealth" | "help" | "insights";

export type AnswerState = "answer" | "abstention" | "error";
export type VerificationOutcome = "verified" | "partial" | "abstained" | "verification_failed";

/** A retrieved citation with provenance; retrieval alone does not verify a claim. */
export interface Citation {
  citationId: string;
  documentId: number;
  contentSha256: string;
  title?: string;
  url: string;
  verified?: boolean;
}

/** Citation display data used by the teammate chat UI. */
export interface CitationEvidence {
  citationId: string;
  title?: string;
  url: string;
  excerpts: string[];
}

/** A citation rendered in chat carries provenance and its matched evidence excerpts. */
export type ChatCitation = Citation & CitationEvidence;

/** Legacy-shaped sample item used only by the isolated demo provider. */
export interface Evidence {
  status: "sample";
  title: string;
  excerpt: string;
  evidenceId?: string;
  url?: string;
}

export interface Message {
  id: string;
  role: "user" | "assistant";
  text: string;
  createdAt: string;
  demo?: boolean;
  state?: AnswerState;
  verification?: VerificationOutcome;
  outcome?: VerificationOutcome;
  abstained?: boolean;
  abstainTitle?: string;
  abstainBody?: string;
  citations?: ChatCitation[];
  /** Transitional sample data; never represents claim verification. */
  evidence?: Evidence | null;
}

export interface Conversation {
  id: string;
  title: string;
  updatedAt: string;
  messages: Message[];
  category?: CategoryId;
}

/** Frontend request state; only backend-supported fields are serialized by chatApi. */
export interface ChatRequest {
  message: string;
  answerLanguage: AnswerLanguage;
  conversationId: string;
  category: CategoryId;
  /** Prior turns are bounded context only; the backend independently validates them. */
  history?: { role: "user" | "assistant"; content: string }[];
}

export interface FaqItem {
  question: string;
  category: Exclude<CategoryId, "all">;
  queryCount?: number;
}

/** Main-branch reply shape, including the fail-closed display state. */
export interface MainAssistantReply {
  state: AnswerState;
  verification?: VerificationOutcome;
  abstained?: boolean;
  text: string;
  demo: boolean;
  abstainTitle?: string;
  abstainBody?: string;
  citations: ChatCitation[];
  evidence?: Evidence | null;
}

/** API-oriented reply shape used by the teammate chat integration. */
export interface ApiAssistantReply {
  outcome: VerificationOutcome;
  state?: AnswerState;
  verification?: VerificationOutcome;
  abstained?: boolean;
  text: string;
  demo?: boolean;
  abstainTitle?: string;
  abstainBody?: string;
  citations: ChatCitation[];
  evidence?: Evidence | null;
}

export type AssistantReply = MainAssistantReply | ApiAssistantReply;
