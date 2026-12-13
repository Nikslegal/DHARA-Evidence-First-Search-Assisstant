export type Language = "en" | "hi";
export type CategoryId =
  | "all"
  | "accounts"
  | "loans"
  | "cards"
  | "digital"
  | "wealth"
  | "help"
  | "insights";

export type EvidenceStatus = "verified" | "sample";

export interface Evidence {
  status: EvidenceStatus;
  title: string;
  excerpt: string;
  url?: string;
  /** Present only when the answering service verified an official source. */
  lastVerified?: string;
}

export interface Message {
  id: string;
  role: "user" | "assistant";
  text: string;
  createdAt: string;
  demo?: boolean;
  abstained?: boolean;
  abstainTitle?: string;
  abstainBody?: string;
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
  language: Language;
  conversationId: string;
  category: CategoryId;
}

export interface FaqItem {
  question: string;
  category: Exclude<CategoryId, "all">;
  /** Supplied by the API; used for ranking only and never displayed as a popularity claim. */
  queryCount?: number;
}

export interface AssistantReply {
  text: string;
  demo: boolean;
  abstained: boolean;
  abstainTitle?: string;
  abstainBody?: string;
  evidence: Evidence | null;
}
