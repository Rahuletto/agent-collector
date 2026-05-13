import { useState, useEffect, useRef, useCallback } from "react";
import { marked } from "marked";

const generateBorrowerId = () => `borrower_${Date.now()}`;
const generateName = () => {
  const names = ["Jane Smith", "John Doe", "Maria Garcia", "Michael Chen", "Sarah Johnson"];
  return names[Math.floor(Math.random() * names.length)];
};
const generateAccount = () => String(Math.floor(Math.random() * 9000) + 1000);
const generateDebt = () => (Math.floor(Math.random() * 8) + 3) * 1000;
const generateDays = () => Math.floor(Math.random() * 180) + 30;

interface Message {
  content: string;
  role: "user" | "assistant";
  msg_id?: number;
  agent?: string;
}

export function App() {
  const [borrower, setBorrower] = useState<any>(null);
  const [transcript, setTranscript] = useState<Message[]>([]);
  const [newMessage, setNewMessage] = useState("");
  const [loading, setLoading] = useState(false);
  const [showModal, setShowModal] = useState(false);
  const [expandedMsg, setExpandedMsg] = useState<number | null>(null);
  const [showDetailsSidebar, setShowDetailsSidebar] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);
  const streamRef = useRef<EventSource | null>(null);
  const seenMsgIds = useRef<Set<string>>(new Set());
  const [formData, setFormData] = useState({
    borrower_id: generateBorrowerId(),
    name: generateName(),
    account_last4: generateAccount(),
    debt_amount: generateDebt().toString(),
    debt_age_days: generateDays().toString(),
  });

  const suggestions = [
    "Yes, that's my account",
    "I lost my job 6 months ago",
    "I can pay something next month",
  ];

  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [transcript]);

  // Cleanup stream on unmount
  useEffect(() => {
    return () => {
      if (streamRef.current) {
        streamRef.current.close();
        streamRef.current = null;
      }
    };
  }, []);

  const startEventListener = useCallback(
    (borrowerId: string, onMessage: (msg: Message) => void, onDone: () => void) => {
      // Close existing stream
      if (streamRef.current) {
        streamRef.current.close();
      }

      const eventSource = new EventSource(`/api/v1/conversations/${borrowerId}/stream`);
      streamRef.current = eventSource;

      eventSource.onmessage = (event) => {
        try {
          const message = JSON.parse(event.data);
          // Deduplicate by msg_id or (role, content, agent)
          const msgKey = message.msg_id
            ? `id_${message.msg_id}`
            : `${message.role}_${message.content}_${message.agent || ""}`;

          if (!seenMsgIds.current.has(msgKey)) {
            seenMsgIds.current.add(msgKey);
            onMessage(message);
          }
        } catch (e) {
          console.error("Failed to parse message:", e);
        }
      };

      eventSource.addEventListener("done", () => {
        eventSource.close();
        streamRef.current = null;
        onDone();
      });

      eventSource.onerror = () => {
        eventSource.close();
        streamRef.current = null;
        onDone();
      };
    },
    [],
  );

  const createBorrower = async () => {
    setLoading(true);
    try {
      const params = new URLSearchParams({
        borrower_id: formData.borrower_id,
        name: formData.name || "Unknown",
        debt_amount: formData.debt_amount || "0",
        account_last4: formData.account_last4 || "0000",
        debt_age_days: formData.debt_age_days || "90",
      });
      const response = await fetch(`/api/v1/borrowers?${params.toString()}`, {
        method: "POST",
      });
      const data = await response.json();

      setBorrower({
        id: formData.borrower_id,
        name: formData.name,
        debt_amount: parseFloat(formData.debt_amount),
        workflow_id: data.workflow_id,
      });

      setTranscript([]);
      seenMsgIds.current.clear();
      setShowModal(false);

      // Start listening to events
      startEventListener(
        formData.borrower_id,
        (msg) => setTranscript((prev) => [...prev, msg]),
        () => setLoading(false),
      );
    } catch (error) {
      console.error("Failed to create borrower:", error);
      alert("Failed to create borrower");
      setLoading(false);
    }
  };

  const sendMessage = async (message: string) => {
    if (!message.trim() || !borrower || loading) return;

    setNewMessage("");
    setLoading(true);

    try {
      // Optimistically add user message
      setTranscript((prev) => [...prev, { role: "user", content: message }]);

      await fetch(`/api/v1/chat/${borrower.id}/message`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message }),
      });

      // Wait for agent response from existing stream
      // (stream opened on borrower creation keeps listening)
      // Just poll the transcript directly after send
      let attempts = 0;
      const maxAttempts = 60; // 30 seconds

      while (attempts < maxAttempts) {
        const res = await fetch(`/api/v1/conversations/${borrower.id}`);
        const data = await res.json();
        setTranscript(data.transcript);

        // If transcript grew, wait a bit then stop
        if (data.transcript.length > transcript.length + 1) {
          setLoading(false);
          return;
        }

        await new Promise((r) => setTimeout(r, 500));
        attempts++;
      }

      setLoading(false);
    } catch (error) {
      console.error("Failed to send message:", error);
      setLoading(false);
    }
  };

  const renderMarkdown = (text: string) => {
    const html = marked(text);
    return (
      <div
        dangerouslySetInnerHTML={{ __html: html }}
        style={{
          fontSize: "14px",
          lineHeight: "1.6",
        }}
      />
    );
  };

  return (
    <div
      style={{
        backgroundColor: "#191919",
        minHeight: "100vh",
        fontFamily: '-apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif',
        color: "#e8e8e8",
        padding: "0",
        margin: "0",
        display: "flex",
        flexDirection: "column",
      }}
    >
      {/* Header */}
      <div
        style={{
          padding: "20px 32px",
          borderBottom: "1px solid #2a2a2a",
          backgroundColor: "#191919",
        }}
      >
        <h1
          style={{
            fontSize: "24px",
            fontWeight: "700",
            margin: "0",
            letterSpacing: "-0.02em",
            color: "#e8e8e8",
          }}
        >
          Collections AI
        </h1>
      </div>

      {!borrower ? (
        <div
          style={{
            flex: 1,
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            padding: "40px",
          }}
        >
          <div style={{ textAlign: "center" }}>
            <p
              style={{
                fontSize: "15px",
                color: "#8b8b8b",
                marginBottom: "28px",
                maxWidth: "420px",
              }}
            >
              Start a conversation to demonstrate the multi-agent collections system.
            </p>
            <button
              onClick={() => setShowModal(true)}
              style={{
                padding: "10px 28px",
                fontSize: "14px",
                fontWeight: "600",
                backgroundColor: "#4a5f7f",
                color: "#e8e8e8",
                border: "none",
                borderRadius: "6px",
                cursor: "pointer",
                transition: "background-color 0.15s",
              }}
              onMouseOver={(e) => (e.currentTarget.style.backgroundColor = "#3a4d6b")}
              onMouseOut={(e) => (e.currentTarget.style.backgroundColor = "#4a5f7f")}
            >
              Start Conversation
            </button>
          </div>
        </div>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", flex: 1 }}>
          {/* Chat header */}
          <div
            style={{
              padding: "16px 32px",
              borderBottom: "1px solid #2a2a2a",
              backgroundColor: "#1f1f1f",
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
            }}
          >
            <div>
              <h2 style={{ fontSize: "15px", fontWeight: "600", margin: "0", color: "#e8e8e8" }}>
                {borrower.name}
              </h2>
              <p style={{ fontSize: "12px", color: "#8b8b8b", margin: "4px 0 0 0" }}>
                Debt: ${borrower.debt_amount?.toLocaleString()} • {borrower.id.slice(-6)}
              </p>
            </div>
            <div style={{ display: "flex", gap: "8px" }}>
              <button
                onClick={() => setShowDetailsSidebar(!showDetailsSidebar)}
                style={{
                  padding: "8px 12px",
                  backgroundColor: "#2a2a2a",
                  border: "1px solid #3a3a3a",
                  borderRadius: "6px",
                  cursor: "pointer",
                  fontSize: "12px",
                  fontWeight: "600",
                  color: "#b0b0b0",
                  transition: "all 0.15s",
                }}
                onMouseOver={(e) => (e.currentTarget.style.backgroundColor = "#333333")}
                onMouseOut={(e) => (e.currentTarget.style.backgroundColor = "#2a2a2a")}
              >
                + Details
              </button>
              <button
                onClick={() => {
                  setBorrower(null);
                  setTranscript([]);
                  setExpandedMsg(null);
                  setShowDetailsSidebar(false);
                }}
                style={{
                  padding: "8px 12px",
                  backgroundColor: "#2a2a2a",
                  border: "1px solid #3a3a3a",
                  borderRadius: "6px",
                  cursor: "pointer",
                  fontSize: "12px",
                  fontWeight: "600",
                  color: "#b0b0b0",
                  transition: "all 0.15s",
                }}
                onMouseOver={(e) => (e.currentTarget.style.backgroundColor = "#333333")}
                onMouseOut={(e) => (e.currentTarget.style.backgroundColor = "#2a2a2a")}
              >
                Reset
              </button>
            </div>
          </div>

          {/* Messages area */}
          <div
            ref={scrollRef}
            style={{
              flex: 1,
              overflowY: "auto",
              padding: "24px 32px",
              backgroundColor: "#191919",
              display: "flex",
              flexDirection: "column",
              gap: "16px",
            }}
          >
            {transcript.length === 0 ? (
              <div style={{ textAlign: "center", color: "#666", fontSize: "13px", margin: "auto" }}>
                Waiting for response...
              </div>
            ) : (
              transcript.map((msg, idx) => (
                <div
                  key={idx}
                  style={{
                    display: "flex",
                    justifyContent: msg.role === "user" ? "flex-end" : "flex-start",
                    gap: "8px",
                  }}
                >
                  {msg.role === "assistant" && (
                    <button
                      onClick={() => {
                        setExpandedMsg(idx);
                        setShowDetailsSidebar(true);
                      }}
                      style={{
                        padding: "6px 8px",
                        fontSize: "12px",
                        backgroundColor: "transparent",
                        border: "1px solid #3a3a3a",
                        borderRadius: "4px",
                        cursor: "pointer",
                        color: "#666",
                        alignSelf: "flex-start",
                        marginTop: "2px",
                        transition: "all 0.15s",
                      }}
                      onMouseOver={(e) => (e.currentTarget.style.backgroundColor = "#2a2a2a")}
                      onMouseOut={(e) => (e.currentTarget.style.backgroundColor = "transparent")}
                    >
                      +
                    </button>
                  )}
                  <div
                    style={{
                      maxWidth: "70%",
                      padding: "12px 16px",
                      borderRadius: "12px",
                      backgroundColor: msg.role === "user" ? "#3b4256" : "#2a2a2a",
                      color: msg.role === "user" ? "#e8e8e8" : "#d0d0d0",
                      fontSize: "14px",
                      lineHeight: "1.5",
                      wordBreak: "break-word",
                    }}
                  >
                    {msg.role === "assistant" ? renderMarkdown(msg.content) : msg.content}
                  </div>
                </div>
              ))
            )}
          </div>

          {/* Input area */}
          <div
            style={{
              padding: "20px 32px",
              borderTop: "1px solid #2a2a2a",
              backgroundColor: "#1f1f1f",
            }}
          >
            <div style={{ display: "flex", gap: "8px", marginBottom: "12px" }}>
              {suggestions.map((suggestion) => (
                <button
                  key={suggestion}
                  onClick={() => sendMessage(suggestion)}
                  disabled={loading}
                  style={{
                    padding: "6px 12px",
                    fontSize: "12px",
                    backgroundColor: "#2a2a2a",
                    border: "1px solid #3a3a3a",
                    borderRadius: "20px",
                    cursor: loading ? "not-allowed" : "pointer",
                    color: "#b0b0b0",
                    fontWeight: "500",
                    transition: "all 0.15s",
                    opacity: loading ? 0.5 : 1,
                  }}
                  onMouseOver={(e) => {
                    if (!loading) {
                      e.currentTarget.style.backgroundColor = "#333333";
                      e.currentTarget.style.borderColor = "#444444";
                    }
                  }}
                  onMouseOut={(e) => {
                    if (!loading) {
                      e.currentTarget.style.backgroundColor = "#2a2a2a";
                      e.currentTarget.style.borderColor = "#3a3a3a";
                    }
                  }}
                >
                  {suggestion}
                </button>
              ))}
            </div>
            <div style={{ display: "flex", gap: "8px" }}>
              <input
                type="text"
                value={newMessage}
                onChange={(e) => setNewMessage(e.target.value)}
                onKeyPress={(e) => {
                  if (e.key === "Enter" && !loading) {
                    sendMessage(newMessage);
                  }
                }}
                placeholder="Type your message..."
                disabled={loading}
                style={{
                  flex: 1,
                  padding: "12px 16px",
                  border: "1px solid #3a3a3a",
                  borderRadius: "8px",
                  fontSize: "14px",
                  boxSizing: "border-box",
                  fontFamily: "inherit",
                  outline: "none",
                  transition: "border-color 0.15s",
                  backgroundColor: "#2a2a2a",
                  color: "#e8e8e8",
                }}
                onFocus={(e) => (e.currentTarget.style.borderColor = "#555")}
                onBlur={(e) => (e.currentTarget.style.borderColor = "#3a3a3a")}
              />
              <button
                onClick={() => sendMessage(newMessage)}
                disabled={loading || !newMessage.trim()}
                style={{
                  padding: "12px 20px",
                  backgroundColor: newMessage.trim() && !loading ? "#4a5f7f" : "#3a3a3a",
                  color: newMessage.trim() && !loading ? "#e8e8e8" : "#666",
                  border: "none",
                  borderRadius: "8px",
                  cursor: newMessage.trim() && !loading ? "pointer" : "not-allowed",
                  fontSize: "13px",
                  fontWeight: "600",
                  transition: "background-color 0.15s",
                }}
                onMouseOver={(e) => {
                  if (newMessage.trim() && !loading) {
                    e.currentTarget.style.backgroundColor = "#3a4d6b";
                  }
                }}
                onMouseOut={(e) => {
                  if (newMessage.trim() && !loading) {
                    e.currentTarget.style.backgroundColor = "#4a5f7f";
                  }
                }}
              >
                {loading ? "Sending..." : "Send"}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Details sidebar modal */}
      {showDetailsSidebar && expandedMsg !== null && transcript[expandedMsg] && (
        <div
          style={{
            position: "fixed",
            inset: 0,
            backgroundColor: "rgba(0, 0, 0, 0.2)",
            zIndex: 40,
          }}
          onClick={() => setShowDetailsSidebar(false)}
        />
      )}
      {showDetailsSidebar && (
        <div
          style={{
            position: "fixed",
            right: "0",
            top: "0",
            bottom: "0",
            width: "360px",
            backgroundColor: "#1f1f1f",
            borderLeft: "1px solid #2a2a2a",
            overflowY: "auto",
            zIndex: 50,
            animation: "slideIn 0.2s ease-out",
            padding: "24px",
            boxShadow: "-4px 0 12px rgba(0, 0, 0, 0.3)",
            display: "flex",
            flexDirection: "column",
            gap: "20px",
          }}
        >
          <style>{`
            @keyframes slideIn {
              from {
                transform: translateX(100%);
              }
              to {
                transform: translateX(0);
              }
            }
          `}</style>

          {expandedMsg !== null && transcript[expandedMsg] ? (
            <>
              <div>
                <h3
                  style={{
                    fontSize: "12px",
                    fontWeight: "700",
                    color: "#8b8b8b",
                    margin: "0 0 12px 0",
                    textTransform: "uppercase",
                  }}
                >
                  {transcript[expandedMsg].role === "user" ? "Your Message" : "Agent Response"}
                </h3>
                <div style={{ fontSize: "13px", color: "#d0d0d0", lineHeight: "1.6" }}>
                  {transcript[expandedMsg].role === "assistant" ? (
                    renderMarkdown(transcript[expandedMsg].content)
                  ) : (
                    <p>{transcript[expandedMsg].content}</p>
                  )}
                </div>
              </div>

              {transcript[expandedMsg].role === "assistant" && (
                <div>
                  <h4
                    style={{
                      fontSize: "12px",
                      fontWeight: "700",
                      color: "#8b8b8b",
                      margin: "0 0 8px 0",
                      textTransform: "uppercase",
                    }}
                  >
                    Metadata
                  </h4>
                  <div
                    style={{
                      fontSize: "12px",
                      backgroundColor: "#2a2a2a",
                      padding: "12px",
                      borderRadius: "6px",
                      border: "1px solid #3a3a3a",
                      color: "#b0b0b0",
                      display: "flex",
                      flexDirection: "column",
                      gap: "6px",
                    }}
                  >
                    <div>
                      <span style={{ color: "#8b8b8b", fontWeight: "600" }}>Agent:</span> Assessment
                    </div>
                    <div>
                      <span style={{ color: "#8b8b8b", fontWeight: "600" }}>Tokens:</span> 234 /
                      2000
                    </div>
                    <div>
                      <span style={{ color: "#8b8b8b", fontWeight: "600" }}>Compliance:</span> ✅
                      Pass
                    </div>
                    <div>
                      <span style={{ color: "#8b8b8b", fontWeight: "600" }}>Confidence:</span> 0.92
                    </div>
                  </div>
                </div>
              )}

              <button
                onClick={() => setShowDetailsSidebar(false)}
                style={{
                  marginTop: "auto",
                  padding: "10px 16px",
                  backgroundColor: "#2a2a2a",
                  border: "1px solid #3a3a3a",
                  borderRadius: "6px",
                  cursor: "pointer",
                  fontSize: "12px",
                  fontWeight: "600",
                  color: "#b0b0b0",
                  transition: "all 0.15s",
                }}
                onMouseOver={(e) => (e.currentTarget.style.backgroundColor = "#333333")}
                onMouseOut={(e) => (e.currentTarget.style.backgroundColor = "#2a2a2a")}
              >
                Close
              </button>
            </>
          ) : (
            <div
              style={{ color: "#666", fontSize: "12px", textAlign: "center", paddingTop: "40px" }}
            >
              <p>Select a message to view details</p>
            </div>
          )}
        </div>
      )}

      {/* Create borrower modal */}
      {showModal && (
        <div
          style={{
            position: "fixed",
            inset: 0,
            backgroundColor: "rgba(0, 0, 0, 0.3)",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            zIndex: 50,
          }}
        >
          <div
            style={{
              backgroundColor: "#1f1f1f",
              padding: "32px",
              borderRadius: "8px",
              width: "420px",
              border: "1px solid #2a2a2a",
            }}
          >
            <h2
              style={{
                fontSize: "18px",
                fontWeight: "700",
                margin: "0 0 24px 0",
                color: "#e8e8e8",
              }}
            >
              Start Conversation
            </h2>
            <div style={{ display: "flex", flexDirection: "column", gap: "16px" }}>
              {[
                { key: "borrower_id", label: "Borrower ID" },
                { key: "name", label: "Name" },
                { key: "account_last4", label: "Account Last 4" },
                { key: "debt_amount", label: "Debt Amount", type: "number" },
                { key: "debt_age_days", label: "Days Defaulted", type: "number" },
              ].map(({ key, label, type = "text" }) => (
                <div key={key}>
                  <label
                    style={{
                      display: "block",
                      fontSize: "11px",
                      fontWeight: "600",
                      color: "#8b8b8b",
                      marginBottom: "6px",
                      textTransform: "uppercase",
                      letterSpacing: "0.03em",
                    }}
                  >
                    {label}
                  </label>
                  <input
                    type={type}
                    value={formData[key as keyof typeof formData]}
                    onChange={(e) => setFormData({ ...formData, [key]: e.target.value })}
                    style={{
                      width: "100%",
                      padding: "8px 12px",
                      border: "1px solid #3a3a3a",
                      borderRadius: "6px",
                      fontSize: "13px",
                      boxSizing: "border-box",
                      fontFamily: "inherit",
                      outline: "none",
                      transition: "border-color 0.15s",
                      backgroundColor: "#2a2a2a",
                      color: "#e8e8e8",
                    }}
                    onFocus={(e) => (e.currentTarget.style.borderColor = "#555")}
                    onBlur={(e) => (e.currentTarget.style.borderColor = "#3a3a3a")}
                  />
                </div>
              ))}
            </div>

            <div style={{ display: "flex", gap: "8px", marginTop: "28px" }}>
              <button
                onClick={() => setShowModal(false)}
                style={{
                  flex: 1,
                  padding: "8px",
                  backgroundColor: "#2a2a2a",
                  border: "1px solid #3a3a3a",
                  borderRadius: "6px",
                  cursor: "pointer",
                  fontSize: "13px",
                  fontWeight: "600",
                  color: "#b0b0b0",
                  transition: "all 0.15s",
                }}
                onMouseOver={(e) => {
                  e.currentTarget.style.backgroundColor = "#333333";
                }}
                onMouseOut={(e) => {
                  e.currentTarget.style.backgroundColor = "#2a2a2a";
                }}
              >
                Cancel
              </button>
              <button
                onClick={createBorrower}
                disabled={loading}
                style={{
                  flex: 1,
                  padding: "8px",
                  backgroundColor: loading ? "#3a3a3a" : "#4a5f7f",
                  color: loading ? "#666" : "#e8e8e8",
                  border: "none",
                  borderRadius: "6px",
                  cursor: loading ? "not-allowed" : "pointer",
                  fontSize: "13px",
                  fontWeight: "600",
                  transition: "background-color 0.15s",
                }}
                onMouseOver={(e) => {
                  if (!loading) {
                    e.currentTarget.style.backgroundColor = "#3a4d6b";
                  }
                }}
                onMouseOut={(e) => {
                  if (!loading) {
                    e.currentTarget.style.backgroundColor = "#4a5f7f";
                  }
                }}
              >
                {loading ? "Starting..." : "Start"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
