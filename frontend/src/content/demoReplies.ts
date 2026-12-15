import type { AssistantReply, Language } from "../types/chat";

const PERSONAL =
  /\b(my account|account number|account balance|my balance|transfer money|send money|otp|password|passcode|login|cvv|upi pin)\b|मेरा खाता|मेरा बैलेंस|पैसे भेज|पासवर्ड|ओटीपी|स्टेटमेंट/i;

function includesAny(text: string, parts: readonly string[]): boolean {
  const haystack = text.toLowerCase();
  return parts.some((part) => haystack.includes(part.toLowerCase()));
}

function topicLead(message: string, language: Language): string {
  if (includesAny(message, ["debit card", "डेबिट"])) {
    return language === "hi"
      ? "आपने डेबिट कार्ड बदलवाने के शुल्क के बारे में पूछा।"
      : "You asked about debit card replacement charges.";
  }
  if (includesAny(message, ["schedule of charges", "शुल्क अनुसूची"])) {
    return language === "hi"
      ? "आपने नवीनतम शुल्क अनुसूची कहाँ मिलेगी, यह पूछा।"
      : "You asked where to find the latest Schedule of Charges.";
  }
  if (includesAny(message, ["document", "दस्तावेज", "दस्तावेज़"])) {
    return language === "hi"
      ? "आपने बचत खाता खोलने के दस्तावेज़ों के बारे में पूछा।"
      : "You asked about documents for opening a savings account.";
  }
  if (includesAny(message, ["compare", "तुलना"])) {
    return language === "hi"
      ? "आपने AU Bank के बचत खातों की तुलना के बारे में पूछा।"
      : "You asked how to compare AU Bank savings accounts.";
  }
  return language === "hi" ? "आपका प्रश्न मिल गया।" : "Your question was received.";
}

function sampleBody(message: string, language: Language): string {
  const lead = topicLead(message, language);
  if (language === "hi") {
    return `${lead}\n\nयह एक नमूना उत्तर है, क्योंकि DHARA की उत्तर सेवा उपलब्ध नहीं है। यह AU Bank का आधिकारिक उत्तर नहीं है। इसमें दस्तावेज़, शुल्क या चरण नहीं दिए गए हैं, और इसे किसी सार्वजनिक स्रोत से जाँचा नहीं गया है।\n\nसेवा जुड़ने पर DHARA, AU Bank की सार्वजनिक जानकारी खोजेगी और जिस आधिकारिक साक्ष्य का उपयोग करेगी, उसे साथ दिखाएगी।`;
  }
  return `${lead}\n\nThis is a sample reply because DHARA's answering service is unavailable. It is not an official AU Bank answer. It does not list documents, charges, or steps, and it has not been checked against a public source.\n\nWhen the service is connected, DHARA will search publicly available AU Bank information and attach the official evidence it used.`;
}

export function serviceAbstain(language: Language): AssistantReply {
  if (language === "hi") {
    return {
      text: "",
      state: "abstention",
      citations: [],
      demo: false,
      abstained: true,
      abstainTitle: "इस उत्तर के साथ विश्वसनीय आधिकारिक साक्ष्य नहीं मिला।",
      abstainBody:
        "DHARA कोई उत्तर नहीं दिखा रही है, क्योंकि सेवा ने ऐसा आधिकारिक स्रोत नहीं दिया जिसे सत्यापित कहा जा सके।",
      evidence: null,
    };
  }
  return {
    text: "",
    state: "abstention",
    citations: [],
    demo: false,
    abstained: true,
    abstainTitle: "Reliable official evidence was not attached to this reply.",
    abstainBody:
      "DHARA is not showing an answer, because the service did not return an official source that can be marked verified.",
    evidence: null,
  };
}

export function createDemoReply(message: string, language: Language): AssistantReply {
  if (PERSONAL.test(message)) {
    if (language === "hi") {
      return {
        text: "",
        state: "abstention",
        citations: [],
        demo: true,
        abstained: true,
        abstainTitle: "मैं इसकी पुष्टि किसी आधिकारिक स्रोत से नहीं कर सकती।",
        abstainBody:
          "DHARA तभी उत्तर देती है जब वह AU Bank की सार्वजनिक जानकारी का साक्ष्य दिखा सके। यह प्रश्न व्यक्तिगत खाते की जानकारी माँगता है, या विश्वसनीय आधिकारिक स्रोत उपलब्ध नहीं है, इसलिए कोई उत्तर नहीं दिखाया जा रहा।",
        evidence: null,
      };
    }
    return {
      text: "",
      state: "abstention",
      citations: [],
      demo: true,
      abstained: true,
      abstainTitle: "I can't confirm this from an official source.",
      abstainBody:
        "DHARA only answers when it can show publicly available AU Bank evidence. This question asks for personal account information, or no reliable official source is available, so no answer is shown.",
      evidence: null,
    };
  }

  return {
    text: sampleBody(message, language),
    state: "answer",
    citations: [],
    demo: true,
    abstained: false,
    evidence: {
      status: "sample",
      title: language === "hi" ? "नमूना साक्ष्य का प्रारूप" : "Sample evidence layout",
      excerpt:
        language === "hi"
          ? "यह क्षेत्र साक्ष्य का पूर्वावलोकन है। सत्यापित उत्तर में आधिकारिक AU Bank पृष्ठ का नाम, उसमें से एक छोटा अंश, उस पृष्ठ की लिंक और जाँच का समय दिखेगा। इस नमूने में कोई आधिकारिक स्रोत नहीं है।"
          : "This block is a preview of the evidence area. A verified reply would name the official AU Bank page, include a short passage from it, link to that page, and show when it was checked. This sample has no official source.",
    },
  };
}
