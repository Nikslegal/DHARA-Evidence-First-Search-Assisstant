import type { Language } from "../types/chat";

export interface Copy {
  subtitle: string;
  description: string;
  navigation: string;
  languageLabel: string;
  english: string;
  hindi: string;
  newConversation: string;
  conversations: string;
  historyToggle: string;
  closeHistory: string;
  emptyHistory: string;
  historyNote: string;
  welcomeTitle: string;
  welcomeSupport: string;
  welcomeNote: string;
  suggestedHeading: string;
  questions: readonly [string, string, string, string];
  placeholder: string;
  send: string;
  voiceStart: string;
  voiceStop: string;
  voiceUnavailable: string;
  voiceListening: string;
  composerHint: string;
  disclaimer: string;
  you: string;
  preparing: string;
  sampleLabel: string;
  sourceVerified: string;
  samplePreview: string;
  showEvidence: string;
  hideEvidence: string;
  visitSource: string;
  opensNewTab: string;
  noSourceLink: string;
  lastVerified: string;
  notVerified: string;
  evidenceLabel: string;
  messageListLabel: string;
}

export const copy: Record<Language, Copy> = {
  en: {
    subtitle: "AI-Powered Banking Information Discovery",
    description: "Ask about AU Bank public information",
    navigation: "Primary",
    languageLabel: "Language",
    english: "English",
    hindi: "हिंदी",
    newConversation: "New conversation",
    conversations: "Conversations",
    historyToggle: "Conversations",
    closeHistory: "Close conversations",
    emptyHistory: "No earlier conversations in this tab.",
    historyNote: "Kept in this browser tab only.",
    welcomeTitle: "Hello! Welcome to DHARA.",
    welcomeSupport: "Find the answer. See the evidence. Take the right next step.",
    welcomeNote:
      "A verified answer shows an orange Source Verified badge and a link to the official page. Until the answering service is connected, replies stay marked as samples.",
    suggestedHeading: "Suggested questions",
    questions: [
      "What documents are required to open a savings account?",
      "What are the debit card replacement charges?",
      "Where can I find the latest Schedule of Charges?",
      "How can I compare AU Bank savings accounts?",
    ],
    placeholder: "Ask DHARA anything about AU Bank...",
    send: "Send",
    voiceStart: "Start voice input",
    voiceStop: "Stop voice input",
    voiceUnavailable: "Voice input is not available in this browser. Type your question instead.",
    voiceListening: "Listening… speak your question, then send it.",
    composerHint: "Enter to send · Shift+Enter for a new line",
    disclaimer: "DHARA answers from public AU Bank sources and shows the evidence it used.",
    you: "You",
    preparing: "DHARA is preparing a reply",
    sampleLabel: "Sample",
    sourceVerified: "Source Verified",
    samplePreview: "Sample preview",
    showEvidence: "Show evidence",
    hideEvidence: "Hide evidence",
    visitSource: "Visit source",
    opensNewTab: "opens in a new tab",
    noSourceLink: "No official link is attached to this sample.",
    lastVerified: "Last verified",
    notVerified: "Not verified",
    evidenceLabel: "Evidence",
    messageListLabel: "Conversation",
  },
  hi: {
    subtitle: "एआई-आधारित बैंकिंग जानकारी खोज",
    description: "AU Bank की सार्वजनिक जानकारी पूछें",
    navigation: "मुख्य",
    languageLabel: "भाषा",
    english: "English",
    hindi: "हिंदी",
    newConversation: "नई बातचीत",
    conversations: "बातचीत",
    historyToggle: "बातचीत",
    closeHistory: "बातचीत बंद करें",
    emptyHistory: "इस टैब में कोई पिछली बातचीत नहीं है।",
    historyNote: "केवल इसी ब्राउज़र टैब में रखी जाती है।",
    welcomeTitle: "नमस्ते! DHARA में आपका स्वागत है।",
    welcomeSupport: "उत्तर पाएँ। साक्ष्य देखें। सही अगला कदम उठाएँ।",
    welcomeNote:
      "सत्यापित उत्तर पर नारंगी “स्रोत सत्यापित” बैज और आधिकारिक पृष्ठ की लिंक दिखती है। उत्तर सेवा जुड़ने तक जवाब नमूने के रूप में चिह्नित रहते हैं।",
    suggestedHeading: "सुझाए गए प्रश्न",
    questions: [
      "बचत खाता खोलने के लिए कौन से दस्तावेज़ आवश्यक हैं?",
      "डेबिट कार्ड बदलवाने का शुल्क क्या है?",
      "नवीनतम शुल्क अनुसूची कहाँ मिल सकती है?",
      "AU Bank के बचत खातों की तुलना कैसे करें?",
    ],
    placeholder: "AU Bank के बारे में DHARA से कुछ भी पूछें...",
    send: "भेजें",
    voiceStart: "वॉइस इनपुट शुरू करें",
    voiceStop: "वॉइस इनपुट रोकें",
    voiceUnavailable: "इस ब्राउज़र में वॉइस इनपुट उपलब्ध नहीं है। अपना प्रश्न टाइप करें।",
    voiceListening: "सुन रही हूँ… प्रश्न बोलें, फिर भेजें।",
    composerHint: "भेजने के लिए Enter · नई पंक्ति के लिए Shift+Enter",
    disclaimer: "DHARA सार्वजनिक AU Bank स्रोतों से उत्तर देती है और उपयोग किया गया साक्ष्य दिखाती है।",
    you: "आप",
    preparing: "DHARA उत्तर तैयार कर रही है",
    sampleLabel: "नमूना",
    sourceVerified: "स्रोत सत्यापित",
    samplePreview: "नमूना झलक",
    showEvidence: "साक्ष्य दिखाएँ",
    hideEvidence: "साक्ष्य छिपाएँ",
    visitSource: "स्रोत देखें",
    opensNewTab: "नए टैब में खुलता है",
    noSourceLink: "इस नमूने के साथ कोई आधिकारिक लिंक नहीं है।",
    lastVerified: "अंतिम सत्यापन",
    notVerified: "सत्यापित नहीं",
    evidenceLabel: "साक्ष्य",
    messageListLabel: "बातचीत",
  },
};
