import type { CategoryId, Language } from "../types/chat";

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
  cancelRequest: string;
  voiceCancel: string;
  voiceUnavailable: string;
  voiceListening: string;
  voiceStarting: string;
  voiceRecording: string;
  voiceProcessing: string;
  voicePermissionDenied: string;
  voiceNoSpeech: string;
  voiceTranscriptReady: string;
  voiceError: string;
  composerHint: string;
  disclaimer: string;
  you: string;
  preparing: string;
  sampleLabel: string;
  sourceVerified: string;
  sourceUnavailable: string;
  verifiedAnswer: string;
  partialAnswer: string;
  partiallyVerified: string;
  safelyAbstained: string;
  verificationFailed: string;
  safeUnavailable: string;
  connectionError: string;
  retryAction: string;
  citationsLabel: string;
  evidenceId: string;
  citationIdLabel: string;
  samplePreview: string;
  showEvidence: string;
  hideEvidence: string;
  visitSource: string;
  opensNewTab: string;
  noSourceLink: string;
  lastUpdated: string;
  lastUpdatedUnavailable: string;
  lastVerified: string;
  notVerified: string;
  evidenceLabel: string;
  messageListLabel: string;
  answerLanguage: string;
  answerAuto: string;
  hinglish: string;
  speechLanguage: string;
  speechEnglish: string;
  speechHindi: string;
  transcriptReview: string;
  chooseTopic: string;
  greeting: string;
  greetingSubtitle: string;
  faqHeading: string;
  faqSubheading: string;
  demoQuestions: string;
  demoNote: string;
  customerQuestions: string;
  topic: string;
  changeTopic: string;
  publicInfo: string;
  quickActions: string;
  profile: string;
  yourDhara: string;
  conversationHistory: string;
  darkMode: string;
  lightMode: string;
  home: string;
  currentScope: string;
  profileBody: string;
  appearance: string;
  currentTopic: string;
  done: string;
  languageName: string;
  errorTitle: string;
  errorBody: string;
  categories: Record<CategoryId, string>;
  categoryDescriptions: Record<CategoryId, string>;
  faqs: Record<string, string>;
  faqTranslations: Record<string, string>;
  claimsVerified: string;
  citationContext: string;
  on: string;
  off: string;
  chatLabel: string;
}

const en: Copy = {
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
    welcomeNote: "DHARA shows only answers accepted by its evidence verifier, with links to the cited source documents.",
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
    cancelRequest: "Cancel response",
    sourceVerified: "Claim verified",
    sourceUnavailable: "Source link unavailable · claim not verified",
    verifiedAnswer: "Verified",
    partialAnswer: "Partial answer",
    partiallyVerified: "Partially Verified",
    safelyAbstained: "No verified answer",
    verificationFailed: "Verification unavailable",
    safeUnavailable: "DHARA could not verify an answer from the available evidence, so no factual answer is shown.",
    connectionError: "Could not reach DHARA’s answering service. Your question is saved; please try again.",
    retryAction: "Retry",
    citationsLabel: "Cited source",
    evidenceId: "Evidence ID",
    citationIdLabel: "Citation ID",
    samplePreview: "Sample preview",
    showEvidence: "Show evidence",
    hideEvidence: "Hide evidence",
    visitSource: "Visit source",
    opensNewTab: "opens in a new tab",
    noSourceLink: "No matching excerpt was returned for this citation.",
    lastUpdated: "Last updated",
    lastUpdatedUnavailable: "Last updated date unavailable",
    lastVerified: "Last verified",
    notVerified: "Not verified",
    evidenceLabel: "Evidence",
    messageListLabel: "Conversation",
    answerLanguage: "Answer language",
    answerAuto: "Match question (automatic)",
    hinglish: "Hinglish",
    speechLanguage: "Speech input language",
    speechEnglish: "English speech (India)",
    speechHindi: "Hindi speech",
    voiceCancel: "Cancel recording",
    voiceStarting: "Starting speech recognition…",
    voiceRecording: "Recording… speak now.",
    voiceProcessing: "Processing speech…",
    voicePermissionDenied: "Microphone permission was denied. Allow access or type your question.",
    voiceNoSpeech: "No speech was detected. Try again or type your question.",
    voiceError: "Speech recognition failed. Try again or type your question.",
    voiceTranscriptReady: "Transcript added. Review or edit it before sending.",
    transcriptReview: "Check recognized product names, amounts, and banking terms before sending.",
    chooseTopic: "Choose a banking topic",
    greeting: "Namaste! I’m DHARA.",
    greetingSubtitle: "What would you like to know about AU Bank today?",
    faqHeading: "Frequently asked questions",
    faqSubheading: "A few questions to help you get started",
    demoQuestions: "DEMO QUESTIONS",
    demoNote: "Sample prompts only · customer query frequency data is not connected yet.",
    customerQuestions: "CUSTOMER QUESTIONS",
    topic: "TOPIC",
    changeTopic: "Change chat topic",
    publicInfo: "PUBLIC INFORMATION",
    quickActions: "Quick actions",
    profile: "Your Profile",
    yourDhara: "YOUR DHARA",
    conversationHistory: "Conversation History",
    darkMode: "Dark Mode",
    lightMode: "Light Mode",
    home: "Home",
    currentScope: "Current topic",
    profileBody: "Your DHARA preferences are kept in this browser. Sign-in and personal banking profile services are not connected.",
    appearance: "Appearance",
    currentTopic: "Current topic",
    done: "Done",
    languageName: "Language",
    errorTitle: "A reply isn’t available right now.",
    errorBody: "DHARA could not reach the answering service. No answer is shown.",
    faqs: {},
    categories: {
      all: "All topics", accounts: "Accounts & deposits", loans: "Loans & credit", cards: "Cards & payments",
      digital: "Digital banking", wealth: "Insurance & investments", help: "Help & customer information", insights: "Blogs & financial insights",
    },
    categoryDescriptions: {
      all: "Explore all banking topics", accounts: "Savings, current accounts and deposits", loans: "Borrowing and credit information",
      cards: "Cards, payments and charges", digital: "Online and mobile banking", wealth: "Insurance and investment information",
      help: "Support and service information", insights: "Articles and financial guidance",
    },
    faqTranslations: {},
    claimsVerified: "Claims verified against cited evidence",
    citationContext: "Cited source material. A source link alone does not verify a claim.",
    on: "ON",
    off: "OFF",
    chatLabel: "DHARA chat",
};

const hi: Copy = {
    ...en,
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
    welcomeNote: "DHARA केवल साक्ष्य सत्यापन के बाद स्वीकार किए गए उत्तर दिखाती है और उद्धृत स्रोत दस्तावेज़ों की लिंक देती है।",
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
    cancelRequest: "जवाब रोकें",
    sourceVerified: "दावा सत्यापित",
    sourceUnavailable: "स्रोत लिंक उपलब्ध नहीं है · दावा सत्यापित नहीं है",
    verifiedAnswer: "सत्यापित",
    partialAnswer: "आंशिक जवाब",
    languageName: "भाषा",
    errorTitle: "अभी जवाब उपलब्ध नहीं है।",
    errorBody: "DHARA जवाब देने वाली सेवा से कनेक्ट नहीं हो सकी। इसलिए कोई जवाब नहीं दिखाया गया है।",
    partiallyVerified: "आंशिक रूप से सत्यापित",
    safelyAbstained: "सत्यापित उत्तर उपलब्ध नहीं",
    verificationFailed: "सत्यापन उपलब्ध नहीं",
    safeUnavailable: "उपलब्ध साक्ष्य से DHARA उत्तर सत्यापित नहीं कर सकी, इसलिए कोई तथ्यात्मक उत्तर नहीं दिखाया गया।",
    connectionError: "DHARA की उत्तर सेवा से संपर्क नहीं हो सका। आपका प्रश्न सहेजा गया है; कृपया फिर प्रयास करें।",
    retryAction: "फिर कोशिश करें",
    citationsLabel: "उद्धृत स्रोत",
    evidenceId: "प्रमाण ID",
    citationIdLabel: "Citation ID",
    samplePreview: "नमूना झलक",
    showEvidence: "साक्ष्य दिखाएँ",
    hideEvidence: "साक्ष्य छिपाएँ",
    visitSource: "स्रोत देखें",
    opensNewTab: "नए टैब में खुलता है",
    noSourceLink: "इस उद्धरण के लिए कोई मेल खाता अंश नहीं मिला।",
    lastUpdated: "अंतिम अपडेट",
    lastUpdatedUnavailable: "अपडेट की तारीख उपलब्ध नहीं है",
    lastVerified: "अंतिम सत्यापन",
    notVerified: "सत्यापित नहीं",
    evidenceLabel: "साक्ष्य",
    messageListLabel: "बातचीत",
    answerLanguage: "उत्तर की भाषा",
    answerAuto: "प्रश्न के अनुसार (स्वचालित)",
    hinglish: "हिंग्लिश",
    speechLanguage: "बोलने की भाषा",
    speechEnglish: "अंग्रेज़ी (भारत)",
    speechHindi: "हिंदी",
    voiceCancel: "रिकॉर्डिंग रद्द करें",
    voiceStarting: "आवाज़ पहचान शुरू हो रही है…",
    voiceRecording: "रिकॉर्डिंग हो रही है… अब बोलें।",
    voiceProcessing: "आवाज़ को समझा जा रहा है…",
    voicePermissionDenied: "माइक्रोफ़ोन की अनुमति नहीं मिली। अनुमति दें या सवाल टाइप करें।",
    voiceNoSpeech: "कोई आवाज़ नहीं मिली। फिर कोशिश करें या सवाल टाइप करें।",
    voiceError: "आवाज़ पहचानने में समस्या हुई। फिर कोशिश करें या सवाल टाइप करें।",
    voiceTranscriptReady: "ट्रांसक्रिप्ट जुड़ गया है। भेजने से पहले जाँचें या संपादित करें।",
    transcriptReview: "भेजने से पहले उत्पाद के नाम, राशि और बैंकिंग शब्द जाँचें।",
    chooseTopic: "बैंकिंग का विषय चुनें",
    greeting: "नमस्ते! मैं DHARA हूँ।",
    greetingSubtitle: "आज आप AU Bank के बारे में क्या जानना चाहेंगे?",
    faqHeading: "अक्सर पूछे जाने वाले सवाल",
    faqSubheading: "शुरुआत के लिए कुछ सवाल",
    demoQuestions: "नमूना सवाल",
    demoNote: "ये केवल नमूना सवाल हैं · ग्राहकों के सवालों का डेटा अभी उपलब्ध नहीं है।",
    customerQuestions: "ग्राहकों के सवाल",
    topic: "विषय",
    changeTopic: "बातचीत का विषय बदलें",
    publicInfo: "सार्वजनिक जानकारी",
    quickActions: "त्वरित विकल्प",
    profile: "आपकी प्रोफ़ाइल",
    yourDhara: "आपकी DHARA",
    conversationHistory: "बातचीत का इतिहास",
    darkMode: "डार्क मोड",
    lightMode: "लाइट मोड",
    home: "होम",
    currentScope: "चुना हुआ विषय",
    profileBody: "आपकी DHARA पसंद इस ब्राउज़र में रखी जाती हैं। साइन-इन और व्यक्तिगत बैंकिंग सेवाएँ जुड़ी नहीं हैं।",
    appearance: "दिखावट",
    currentTopic: "चुना हुआ विषय",
    done: "हो गया",
    categories: {
      all: "सभी विषय", accounts: "खाते और जमा", loans: "लोन और क्रेडिट", cards: "कार्ड और भुगतान",
      digital: "डिजिटल बैंकिंग", wealth: "बीमा और निवेश", help: "सहायता और ग्राहक जानकारी", insights: "लेख और वित्तीय जानकारी",
    },
    categoryDescriptions: {
      all: "बैंकिंग के सभी विषय देखें", accounts: "बचत, चालू खाते और जमा", loans: "लोन और क्रेडिट की जानकारी",
      cards: "कार्ड, भुगतान और शुल्क", digital: "ऑनलाइन और मोबाइल बैंकिंग", wealth: "बीमा और निवेश की जानकारी",
      help: "सहायता और सेवा की जानकारी", insights: "लेख और वित्तीय मार्गदर्शन",
    },
    faqTranslations: {
      "What documents are required to open a savings account?": "बचत खाता खोलने के लिए कौन से दस्तावेज़ चाहिए?",
      "What documents are needed to open a savings account?": "बचत खाता खोलने के लिए कौन से दस्तावेज़ चाहिए?",
      "How can I learn about account features and fees?": "खाते की सुविधाओं और शुल्क की जानकारी कैसे पाएँ?",
      "What types of loans can I explore with AU Bank?": "AU Bank में कौन-कौन से लोन उपलब्ध हैं?",
      "Where can I find information about loan eligibility?": "लोन की पात्रता की जानकारी कहाँ मिलेगी?",
      "How do I report a lost or damaged debit card?": "खोए या खराब डेबिट कार्ड की सूचना कैसे दें?",
      "Where can I find card charges and limits?": "कार्ड के शुल्क और सीमाएँ कहाँ देखें?",
      "How can I access digital banking support?": "डिजिटल बैंकिंग की सहायता कैसे पाएँ?",
      "Where can I find help with mobile banking?": "मोबाइल बैंकिंग में मदद कहाँ मिलेगी?",
      "Where can I find information about insurance products?": "बीमा उत्पादों की जानकारी कहाँ मिलेगी?",
      "What investment information is available publicly?": "निवेश से जुड़ी कौन सी सार्वजनिक जानकारी उपलब्ध है?",
      "How can I contact AU Bank customer support?": "AU Bank ग्राहक सहायता से संपर्क कैसे करें?",
      "Where can I find the latest Schedule of Charges?": "नवीनतम शुल्क सूची कहाँ मिलेगी?",
      "Where can I read AU Bank financial insights?": "AU Bank की वित्तीय जानकारी कहाँ पढ़ें?",
      "How can I learn about managing savings?": "बचत को संभालने के तरीके कैसे जानें?",
    },
    faqs: {
      "What documents are required to open a savings account?": "बचत खाता खोलने के लिए कौन से दस्तावेज़ आवश्यक हैं?",
      "What documents are needed to open a savings account?": "बचत खाता खोलने के लिए कौन से दस्तावेज़ चाहिए?",
      "What are the debit card replacement charges?": "डेबिट कार्ड बदलने का शुल्क कितना है?",
      "Where can I find the latest Schedule of Charges?": "नवीनतम Schedule of Charges कहाँ मिलेगा?",
      "How can I compare AU Bank savings accounts?": "मैं AU Bank के बचत खातों की तुलना कैसे कर सकता हूँ?",
      "How can I learn about account features and fees?": "खाते की सुविधाओं और शुल्क के बारे में जानकारी कैसे मिलेगी?",
      "What types of loans can I explore with AU Bank?": "मैं AU Bank में किस प्रकार के लोन देख सकता हूँ?",
      "Where can I find information about loan eligibility?": "लोन की पात्रता के बारे में जानकारी कहाँ मिलेगी?",
      "How do I report a lost or damaged debit card?": "खोए या खराब हुए डेबिट कार्ड की शिकायत कैसे करें?",
      "Where can I find card charges and limits?": "कार्ड के शुल्क और सीमाओं की जानकारी कहाँ देखें?",
      "How can I access digital banking support?": "डिजिटल बैंकिंग सहायता कैसे प्राप्त करें?",
      "Where can I find help with mobile banking?": "मोबाइल बैंकिंग के लिए सहायता कहाँ मिलेगी?",
      "Where can I find information about insurance products?": "बीमा उत्पादों के बारे में जानकारी कहाँ मिलेगी?",
      "What investment information is available publicly?": "निवेश से जुड़ी कौन-सी सार्वजनिक जानकारी उपलब्ध है?",
      "How can I contact AU Bank customer support?": "AU Bank ग्राहक सहायता से संपर्क कैसे करें?",
      "Where can I read AU Bank financial insights?": "AU Bank की वित्तीय जानकारी और लेख कहाँ पढ़ सकते हैं?",
      "How can I learn about managing savings?": "बचत को बेहतर तरीके से प्रबंधित करने की जानकारी कैसे मिलेगी?",
    },
    claimsVerified: "साक्ष्यों से दावों की पुष्टि हुई",
    citationContext: "उद्धृत स्रोत सामग्री। केवल स्रोत लिंक होने से दावा सत्यापित नहीं होता।",
    on: "चालू",
    off: "बंद",
    chatLabel: "DHARA से बातचीत",
};

export const copy: Record<Language, Copy> = { en, hi };

export function categoryLabel(id: CategoryId, language: Language): string {
  return copy[language].categories[id];
}

export function faqLabel(question: string, language: Language): string {
  const labels = copy[language];
  return labels.faqTranslations[question] ?? labels.faqs[question] ?? question;
}
