export type Language = "en" | "hi";
export type CategoryId = "all" | "accounts" | "loans" | "cards" | "digital" | "wealth" | "help" | "insights";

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

export interface ChatRequest {
  message: string;
  conversationId: string;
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
}
