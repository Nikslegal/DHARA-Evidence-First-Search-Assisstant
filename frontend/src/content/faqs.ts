import type { CategoryId, FaqItem } from "../types/chat";

export interface CategoryOption {
  id: CategoryId;
  label: string;
  icon: string;
}

export const categories: CategoryOption[] = [
  { id: "all", label: "All Topics", icon: "✦" },
  { id: "accounts", label: "Accounts & Deposits", icon: "▤" },
  { id: "loans", label: "Loans & Credit", icon: "↗" },
  { id: "cards", label: "Cards & Payments", icon: "▣" },
  { id: "digital", label: "Digital Banking", icon: "⌘" },
  { id: "wealth", label: "Insurance & Investments", icon: "◈" },
  { id: "help", label: "Help & Customer Information", icon: "♡" },
  { id: "insights", label: "Blogs & Financial Insights", icon: "◷" },
];

/** Clearly marked demo questions until the anonymised FAQ endpoint is available. */
export const demoFaqs: FaqItem[] = [
  { category: "accounts", question: "What documents are needed to open a savings account?" },
  { category: "accounts", question: "How can I learn about account features and fees?" },
  { category: "loans", question: "What types of loans can I explore with AU Bank?" },
  { category: "loans", question: "Where can I find information about loan eligibility?" },
  { category: "cards", question: "How do I report a lost or damaged debit card?" },
  { category: "cards", question: "Where can I find card charges and limits?" },
  { category: "digital", question: "How can I access digital banking support?" },
  { category: "digital", question: "Where can I find help with mobile banking?" },
  { category: "wealth", question: "Where can I find information about insurance products?" },
  { category: "wealth", question: "What investment information is available publicly?" },
  { category: "help", question: "How can I contact AU Bank customer support?" },
  { category: "help", question: "Where can I find the latest Schedule of Charges?" },
  { category: "insights", question: "Where can I read AU Bank financial insights?" },
  { category: "insights", question: "How can I learn about managing savings?" },
];

export function categoryLabel(id: CategoryId): string {
  return categories.find((category) => category.id === id)?.label ?? categories[0].label;
}
