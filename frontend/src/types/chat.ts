export type Language = "en" | "hi";
export type RequestedLanguage = "auto" | "english" | "hindi" | "hinglish";
export type CategoryId = "all" | "accounts" | "loans" | "cards" | "digital" | "wealth" | "help" | "insights";
export type ChatErrorCode =
  | "conversation_unavailable"
  | "conversation_not_found"
  | "conflict"
  | "validation"
  | "verification"
  | "service_unavailable"
  | "timeout"
  | "network"
  | "unexpected"
  | "invalid_response"
  | "configuration";

/** A retrieved citation. Retrieval alone does not establish that a claim is verified. */
export interface Citation {
  citationId: string;
  documentId: number;
  contentSha256: string;
  title?: string;
  url: string;
  verified?: boolean;
}
/** Legacy-shaped sample item used only by the isolated demo provider. */
export interface Evidence {
  status: "sample";
  title: string;
  excerpt: string;
  evidenceId?: string;
  url?: string;
}

export type AnswerState = "answer" | "abstention" | "error";

export interface Message {
  id: string;
  role: "user" | "assistant";
  text: string;
  createdAt: string;
  demo?: boolean;
  state?: AnswerState;
  verification?: "verified" | "partial" | "abstained" | "verification_failed";
  abstained?: boolean;
  abstainTitle?: string;
  abstainBody?: string;
  citations?: Citation[];
  errorCode?: ChatErrorCode;
  retryable?: boolean;
  /** Transitional sample data; never represents claim verification. */
  evidence?: Evidence | null;
}

export interface Conversation {
  id: string;
  title: string;
  updatedAt: string;
  messages: Message[];
  category?: CategoryId;
  backendConversationId?: string;
}

export interface ChatRequest {
  message: string;
  conversationId: string | null;
  clientMessageId: string;
  requestedLanguage: RequestedLanguage;
  category: CategoryId;
}

export interface FaqItem {
  question: string;
  category: Exclude<CategoryId, "all">;
  queryCount?: number;
}

export interface AssistantReply {
  state: AnswerState;
  verification?: "verified" | "partial" | "abstained" | "verification_failed";
  abstained?: boolean;
  text: string;
  demo: boolean;
  abstainTitle?: string;
  abstainBody?: string;
  citations: Citation[];
  evidence?: Evidence | null;
  conversationId?: string;
}
