#!/usr/bin/env bun
/**
 * Automated E2E test: Full collections pipeline
 * 
 * Run with:  bun scripts/test-demo.ts
 * 
 * Logs to: ./logs/demo-*.json
 */

import { writeFileSync, mkdirSync } from "fs";
import { join } from "path";

const LOG_DIR = "./logs";
const API_URL = "http://localhost:8000/api/v1";

interface LogEntry {
  timestamp: string;
  step: string;
  status: "success" | "error" | "info";
  data?: any;
  error?: string;
}

const logs: LogEntry[] = [];

function log(step: string, status: "success" | "error" | "info", data?: any, error?: string) {
  const entry: LogEntry = {
    timestamp: new Date().toISOString(),
    step,
    status,
    data,
    error,
  };
  logs.push(entry);
  console.log(`[${status.toUpperCase()}] ${step}`, data ? JSON.stringify(data, null, 2) : "");
}

async function wait(ms: number) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function testCreateBorrower() {
  console.log("\n📝 TEST 1: Create Borrower");
  try {
    const borrowerId = `test_${Date.now()}`;
    const res = await fetch(
      `${API_URL}/borrowers?borrower_id=${borrowerId}&name=Test%20User&debt_amount=5000&account_last4=5678&debt_age_days=90`,
      { method: "POST" }
    );

    if (!res.ok) {
      throw new Error(`HTTP ${res.status}`);
    }

    const data = await res.json();
    log("create_borrower", "success", { borrowerId, ...data });
    return borrowerId;
  } catch (e) {
    log("create_borrower", "error", null, String(e));
    throw e;
  }
}

async function testGetConversation(borrowerId: string) {
  console.log("\n📋 TEST 2: Get Conversation (initial)");
  try {
    const res = await fetch(`${API_URL}/conversations/${borrowerId}`);

    if (!res.ok) {
      throw new Error(`HTTP ${res.status}`);
    }

    const data = await res.json();
    log("get_conversation_initial", "success", {
      borrowerId,
      borrower: data.borrower,
      transcript_length: data.transcript?.length || 0,
    });
  } catch (e) {
    log("get_conversation_initial", "error", null, String(e));
    throw e;
  }
}

async function testSendMessage(borrowerId: string, message: string, index: number) {
  console.log(`\n💬 TEST 3.${index}: Send Message`);
  try {
    const res = await fetch(`${API_URL}/chat/${borrowerId}/message`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message }),
    });

    if (!res.ok) {
      throw new Error(`HTTP ${res.status}`);
    }

    const data = await res.json();
    log(`send_message_${index}`, "success", { borrowerId, message, ...data });
  } catch (e) {
    log(`send_message_${index}`, "error", null, String(e));
    throw e;
  }
}

async function testTranscriptGrowth(borrowerId: string, expectedMin: number) {
  console.log(`\n📊 TEST 4: Check Transcript Growth (expecting ≥ ${expectedMin} messages)`);
  try {
    const res = await fetch(`${API_URL}/conversations/${borrowerId}`);

    if (!res.ok) {
      throw new Error(`HTTP ${res.status}`);
    }

    const data = await res.json();
    const transcriptLength = data.transcript?.length || 0;

    if (transcriptLength >= expectedMin) {
      log("transcript_growth", "success", {
        borrowerId,
        transcript_length: transcriptLength,
        expected_min: expectedMin,
      });
      return true;
    } else {
      log("transcript_growth", "error", {
        borrowerId,
        transcript_length: transcriptLength,
        expected_min: expectedMin,
      });
      return false;
    }
  } catch (e) {
    log("transcript_growth", "error", null, String(e));
    throw e;
  }
}

async function testFullFlow() {
  console.log("🚀 Starting E2E Test Suite");
  console.log("=" + "=".repeat(60));

  try {
    // 1. Create borrower
    const borrowerId = await testCreateBorrower();
    await wait(1000);

    // 2. Get initial conversation
    await testGetConversation(borrowerId);
    await wait(1000);

    // 3. Send assessment messages
    const messages = [
      "Yes, that's my account",
      "I lost my job 6 months ago, struggling with payments",
    ];

    for (let i = 0; i < messages.length; i++) {
      await testSendMessage(borrowerId, messages[i], i + 1);
      await wait(2000); // Wait for agent to process
    }

    // 4. Check transcript growth
    const success = await testTranscriptGrowth(borrowerId, messages.length * 2);

    // 5. Get final conversation
    console.log("\n📋 TEST 5: Get Conversation (final)");
    const finalRes = await fetch(`${API_URL}/conversations/${borrowerId}`);
    const finalData = await finalRes.json();
    log("get_conversation_final", "success", {
      borrowerId,
      transcript_length: finalData.transcript?.length || 0,
      messages: finalData.transcript,
    });

    // Summary
    console.log("\n" + "=".repeat(60));
    console.log("✅ Test Suite Complete\n");
    console.log(`Summary:`);
    console.log(`  - Borrower ID: ${borrowerId}`);
    console.log(`  - Messages sent: ${messages.length}`);
    console.log(`  - Transcript growth: ${success ? "✅ PASS" : "❌ FAIL"}`);
    console.log(`  - Total log entries: ${logs.length}`);

    return borrowerId;
  } catch (e) {
    console.error("\n❌ Test Suite Failed:", e);
    throw e;
  }
}

async function main() {
  try {
    // Create logs directory
    mkdirSync(LOG_DIR, { recursive: true });

    // Run tests
    const borrowerId = await testFullFlow();

    // Save logs
    const logFile = join(LOG_DIR, `demo-${new Date().toISOString().split("T")[0]}.json`);
    writeFileSync(logFile, JSON.stringify(logs, null, 2));
    console.log(`\n📁 Logs saved to: ${logFile}`);

    // Save summary
    const summary = {
      timestamp: new Date().toISOString(),
      borrower_id: borrowerId,
      total_entries: logs.length,
      success_count: logs.filter((l) => l.status === "success").length,
      error_count: logs.filter((l) => l.status === "error").length,
      entries: logs,
    };

    const summaryFile = join(LOG_DIR, `summary-${Date.now()}.json`);
    writeFileSync(summaryFile, JSON.stringify(summary, null, 2));
    console.log(`📊 Summary saved to: ${summaryFile}`);

    process.exit(0);
  } catch (e) {
    console.error("Fatal error:", e);
    process.exit(1);
  }
}

main();
