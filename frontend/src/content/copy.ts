import type { CategoryId, Language } from "../types/chat";

export interface Copy {
  subtitle: string; description: string; navigation: string; languageLabel: string; english: string; hindi: string;
  newConversation: string; conversations: string; historyToggle: string; closeHistory: string; emptyHistory: string; historyNote: string;
  welcomeTitle: string; welcomeSupport: string; welcomeNote: string; suggestedHeading: string; questions: readonly [string,string,string,string];
  placeholder: string; send: string; cancelRequest: string; voiceStart: string; voiceStop: string; voiceCancel: string; voiceUnavailable: string; voiceStarting: string; voiceRecording: string; voiceProcessing: string; voicePermissionDenied: string; voiceNoSpeech: string; voiceError: string; voiceTranscriptReady: string; composerHint: string;
  disclaimer: string; you: string; preparing: string; sampleLabel: string; sourceVerified: string; samplePreview: string; showEvidence: string;
  hideEvidence: string; visitSource: string; opensNewTab: string; noSourceLink: string; sourceUnavailable: string; lastUpdated: string; lastUpdatedUnavailable: string; lastVerified: string; notVerified: string;
  evidenceLabel: string; messageListLabel: string; quickActions: string; yourDhara: string; profile: string; conversationHistory: string; publicInfo: string;
  darkMode: string; lightMode: string; home: string; currentScope: string; chooseTopic: string; greeting: string; greetingSubtitle: string; on: string; off: string;
  faqHeading: string; faqSubheading: string; demoQuestions: string; customerQuestions: string; demoNote: string; topic: string; changeTopic: string;
  evidenceId: string; citationIdLabel: string; profileBody: string; languageName: string; appearance: string; currentTopic: string; done: string; chatLabel: string; errorTitle: string; errorBody: string; verifiedAnswer: string; partialAnswer: string;
  categories: Record<CategoryId, string>; categoryDescriptions: Record<CategoryId, string>;
  faqs: Record<string, string>;
}

const en: Copy = {
  subtitle:"AI-Powered Banking Information Discovery", description:"Ask about AU Bank public information", navigation:"Primary navigation", languageLabel:"Language", english:"English", hindi:"हिंदी",
  newConversation:"New conversation", conversations:"Conversations", historyToggle:"Conversation history", closeHistory:"Close conversation history", emptyHistory:"No earlier conversations in this tab.", historyNote:"Kept in this browser tab only.",
  welcomeTitle:"Hello! Welcome to DHARA.", welcomeSupport:"Find the answer. See the evidence. Take the right next step.", welcomeNote:"Sources help you review an answer. A citation alone does not mean a claim has been verified.", suggestedHeading:"Suggested questions", questions:["What documents are required to open a savings account?","What are the debit card replacement charges?","Where can I find the latest Schedule of Charges?","How can I compare AU Bank savings accounts?"],
  placeholder:"Ask DHARA anything about AU Bank…", send:"Send", cancelRequest:"Cancel response", voiceStart:"Start voice input", voiceStop:"Stop and transcribe", voiceCancel:"Cancel recording", voiceUnavailable:"Speech recognition is not supported in this browser. You can still type.", voiceStarting:"Starting speech recognition…", voiceRecording:"Recording… speak now.", voiceProcessing:"Processing speech…", voicePermissionDenied:"Microphone access was denied. Allow access or type your question.", voiceNoSpeech:"No speech was detected. Try again or type your question.", voiceError:"Speech recognition failed. Try again or type your question.", voiceTranscriptReady:"Transcript added. Review or edit it before sending.", composerHint:"Enter to send · Shift+Enter for a new line", disclaimer:"DHARA answers from public AU Bank sources and shows the evidence it used.", you:"You", preparing:"DHARA is preparing a reply", sampleLabel:"Sample", sourceVerified:"Claim verified", samplePreview:"Source found · claim not verified", showEvidence:"Show evidence", hideEvidence:"Hide evidence", visitSource:"Official source URL", opensNewTab:"opens in a new tab", noSourceLink:"No source link is attached.", sourceUnavailable:"Source link unavailable · claim not verified", lastUpdated:"Last updated", lastUpdatedUnavailable:"Last updated date unavailable", lastVerified:"Last verified", notVerified:"Not verified", evidenceLabel:"Evidence", messageListLabel:"Conversation",
  quickActions:"Quick actions", yourDhara:"YOUR DHARA", profile:"Profile", conversationHistory:"Conversation history", publicInfo:"PUBLIC INFORMATION", darkMode:"Dark mode", lightMode:"Light mode", home:"Home", currentScope:"Current topic", chooseTopic:"Choose a banking topic", greeting:"Namaste! I’m DHARA.", greetingSubtitle:"What would you like to know about AU Bank today?", on:"ON", off:"OFF", faqHeading:"Frequently asked questions", faqSubheading:"A few questions to help you get started", demoQuestions:"DEMO QUESTIONS", customerQuestions:"CUSTOMER QUESTIONS", demoNote:"Sample prompts only · customer question data is not connected yet.", topic:"TOPIC", changeTopic:"Change chat topic", evidenceId:"Evidence ID", citationIdLabel:"Citation ID", profileBody:"Your DHARA preferences are kept in this browser. Sign-in and personal banking profile services are not connected.", languageName:"Language", appearance:"Appearance", currentTopic:"Current topic", done:"Done", chatLabel:"DHARA chat", errorTitle:"A reply isn’t available right now.", errorBody:"DHARA could not reach the answering service. No answer is shown.", verifiedAnswer:"Verified", partialAnswer:"Partial answer",
  categories:{all:"All topics",accounts:"Accounts & deposits",loans:"Loans & credit",cards:"Cards & payments",digital:"Digital banking",wealth:"Insurance & investments",help:"Help & customer information",insights:"Blogs & financial insights"},
  categoryDescriptions:{all:"Explore all banking topics",accounts:"Savings, current accounts and deposits",loans:"Borrowing and credit information",cards:"Cards, payments and charges",digital:"Online and mobile banking",wealth:"Insurance and investment information",help:"Support and service information",insights:"Articles and financial guidance"},
  faqs:{}
};

const hi: Copy = {
  ...en,
  subtitle:"AI-संचालित बैंकिंग जानकारी खोज",
  description:"AU Bank की सार्वजनिक जानकारी के बारे में पूछें",
  navigation:"मुख्य नेविगेशन",
  languageLabel:"भाषा",
  english:"English",
  hindi:"हिंदी",
  newConversation:"नई बातचीत",
  conversations:"बातचीत",
  historyToggle:"बातचीत का इतिहास",
  closeHistory:"इतिहास बंद करें",
  emptyHistory:"इस टैब में कोई पुरानी बातचीत नहीं है।",
  historyNote:"यह जानकारी केवल इसी ब्राउज़र टैब में रखी जाती है।",
  welcomeTitle:"नमस्ते! DHARA में आपका स्वागत है।",
  welcomeSupport:"जवाब जानें। प्रमाण देखें। सही अगला कदम चुनें।",
  welcomeNote:"स्रोत आपको जवाब की जाँच करने में मदद करते हैं। केवल citation होने का अर्थ यह नहीं कि दावा सत्यापित है।",
  suggestedHeading:"सुझाए गए सवाल",
  questions:[
    "बचत खाता खोलने के लिए कौन से दस्तावेज़ चाहिए?",
    "डेबिट कार्ड बदलने का शुल्क कितना है?",
    "नवीनतम Schedule of Charges कहाँ मिलेगा?",
    "मैं AU Bank के बचत खातों की तुलना कैसे कर सकता हूँ?"
  ],
  placeholder:"AU Bank के बारे में DHARA से कुछ भी पूछें…",
  send:"भेजें",
  cancelRequest:"जवाब रोकें",
  voiceStart:"आवाज़ से सवाल पूछें",
  voiceStop:"रोकें और लिखित रूप में बदलें",
  voiceCancel:"रिकॉर्डिंग रद्द करें",
  voiceUnavailable:"इस ब्राउज़र में Speech Recognition उपलब्ध नहीं है। आप टाइप करके पूछ सकते हैं।",
  voiceStarting:"Speech Recognition शुरू हो रहा है…",
  voiceRecording:"रिकॉर्डिंग चालू है… बोलें।",
  voiceProcessing:"आवाज़ को टेक्स्ट में बदला जा रहा है…",
  voicePermissionDenied:"माइक्रोफ़ोन की अनुमति नहीं मिली। अनुमति दें या अपना सवाल टाइप करें।",
  voiceNoSpeech:"कोई आवाज़ नहीं मिली। दोबारा कोशिश करें या सवाल टाइप करें।",
  voiceError:"आवाज़ पहचानने में समस्या हुई। दोबारा कोशिश करें या सवाल टाइप करें।",
  voiceTranscriptReady:"आपकी आवाज़ टेक्स्ट में बदल गई है। भेजने से पहले जाँच लें।",
  composerHint:"भेजने के लिए Enter दबाएँ · नई लाइन के लिए Shift+Enter",
  disclaimer:"DHARA, AU Bank के सार्वजनिक स्रोतों से जवाब देता है और उपयोग किए गए प्रमाण दिखाता है।",
  you:"आप",
  preparing:"DHARA जवाब तैयार कर रहा है",
  sampleLabel:"नमूना",
  sourceVerified:"दावा सत्यापित",
  samplePreview:"स्रोत मिला · दावा सत्यापित नहीं है",
  showEvidence:"प्रमाण दिखाएँ",
  hideEvidence:"प्रमाण छिपाएँ",
  visitSource:"आधिकारिक स्रोत URL",
  opensNewTab:"नए टैब में खुलेगा",
  noSourceLink:"कोई स्रोत लिंक उपलब्ध नहीं है।",
  sourceUnavailable:"स्रोत लिंक उपलब्ध नहीं है · दावा सत्यापित नहीं है",
  lastUpdated:"अंतिम अपडेट",
  lastUpdatedUnavailable:"अपडेट की तारीख उपलब्ध नहीं है",
  lastVerified:"अंतिम सत्यापन",
  notVerified:"सत्यापित नहीं",
  evidenceLabel:"प्रमाण और स्रोत",
  messageListLabel:"बातचीत",
  quickActions:"त्वरित विकल्प",
  yourDhara:"आपका DHARA",
  profile:"प्रोफ़ाइल",
  conversationHistory:"बातचीत का इतिहास",
  publicInfo:"सार्वजनिक जानकारी",
  darkMode:"डार्क मोड",
  lightMode:"लाइट मोड",
  home:"होम",
  currentScope:"वर्तमान विषय",
  chooseTopic:"बैंकिंग विषय चुनें",
  greeting:"नमस्ते! मैं DHARA हूँ।",
  greetingSubtitle:"आज आप AU Bank के बारे में क्या जानना चाहेंगे?",
  on:"चालू",
  off:"बंद",
  faqHeading:"अक्सर पूछे जाने वाले सवाल",
  faqSubheading:"शुरुआत करने के लिए कुछ सवाल",
  demoQuestions:"डेमो सवाल",
  customerQuestions:"ग्राहकों के सवाल",
  demoNote:"ये केवल नमूना सवाल हैं। ग्राहक सवालों का डेटा अभी कनेक्ट नहीं है।",
  topic:"विषय",
  changeTopic:"चैट का विषय बदलें",
  evidenceId:"प्रमाण ID",
  citationIdLabel:"Citation ID",
  profileBody:"आपकी DHARA प्राथमिकताएँ इसी ब्राउज़र में रखी जाती हैं। Sign-in और व्यक्तिगत बैंकिंग प्रोफ़ाइल सेवाएँ अभी कनेक्ट नहीं हैं।",
  languageName:"भाषा",
  appearance:"दिखावट",
  currentTopic:"वर्तमान विषय",
  done:"हो गया",
  chatLabel:"DHARA चैट",
  errorTitle:"अभी जवाब उपलब्ध नहीं है।",
  errorBody:"DHARA जवाब देने वाली सेवा से कनेक्ट नहीं हो सका। इसलिए कोई जवाब नहीं दिखाया गया है।",
  verifiedAnswer:"सत्यापित",
  partialAnswer:"आंशिक जवाब",
  categories:{
    all:"सभी विषय",
    accounts:"खाते और जमा",
    loans:"लोन और क्रेडिट",
    cards:"कार्ड और भुगतान",
    digital:"डिजिटल बैंकिंग",
    wealth:"बीमा और निवेश",
    help:"सहायता और ग्राहक जानकारी",
    insights:"ब्लॉग और वित्तीय जानकारी"
  },
  categoryDescriptions:{
    all:"सभी बैंकिंग विषय देखें",
    accounts:"बचत खाते, चालू खाते और जमा",
    loans:"लोन और क्रेडिट संबंधी जानकारी",
    cards:"कार्ड, भुगतान और शुल्क",
    digital:"ऑनलाइन और मोबाइल बैंकिंग",
    wealth:"बीमा और निवेश संबंधी जानकारी",
    help:"सहायता और सेवाओं की जानकारी",
    insights:"लेख और वित्तीय मार्गदर्शन"
  },
  faqs:{
    "What documents are needed to open a savings account?":"बचत खाता खोलने के लिए कौन से दस्तावेज़ चाहिए?",
    "What documents are required to open a savings account?":"बचत खाता खोलने के लिए कौन से दस्तावेज़ आवश्यक हैं?",
    "What are the debit card replacement charges?":"डेबिट कार्ड बदलने का शुल्क कितना है?",
    "Where can I find the latest Schedule of Charges?":"नवीनतम Schedule of Charges कहाँ मिलेगा?",
    "How can I compare AU Bank savings accounts?":"मैं AU Bank के बचत खातों की तुलना कैसे कर सकता हूँ?",
    "How can I learn about account features and fees?":"खाते की सुविधाओं और शुल्क के बारे में जानकारी कैसे मिलेगी?",
    "What types of loans can I explore with AU Bank?":"मैं AU Bank में किस प्रकार के लोन देख सकता हूँ?",
    "Where can I find information about loan eligibility?":"लोन की पात्रता के बारे में जानकारी कहाँ मिलेगी?",
    "How do I report a lost or damaged debit card?":"खोए या खराब हुए डेबिट कार्ड की शिकायत कैसे करें?",
    "Where can I find card charges and limits?":"कार्ड के शुल्क और सीमाओं की जानकारी कहाँ मिलेगी?",
    "How can I access digital banking support?":"डिजिटल बैंकिंग सहायता कैसे प्राप्त करें?",
    "Where can I find help with mobile banking?":"मोबाइल बैंकिंग के लिए सहायता कहाँ मिलेगी?",
    "Where can I find information about insurance products?":"बीमा उत्पादों के बारे में जानकारी कहाँ मिलेगी?",
    "What investment information is available publicly?":"निवेश से जुड़ी कौन-सी सार्वजनिक जानकारी उपलब्ध है?",
    "How can I contact AU Bank customer support?":"AU Bank ग्राहक सहायता से संपर्क कैसे करें?",
    "Where can I read AU Bank financial insights?":"AU Bank की वित्तीय जानकारी और लेख कहाँ पढ़ सकते हैं?",
    "How can I learn about managing savings?":"बचत को बेहतर तरीके से प्रबंधित करने की जानकारी कैसे मिलेगी?"
  }
};

export const copy: Record<Language, Copy> = { en, hi };
export function categoryLabel(id: CategoryId, language: Language): string { return copy[language].categories[id]; }
export function faqLabel(question: string, language: Language): string { return language === "hi" ? (hi.faqs[question] ?? question) : question; }
