"""Quick terminal test of the agent: python test_agent.py"""
import os, sys, time
from dotenv import load_dotenv
load_dotenv()
from agent import run_agent, DEFAULT_MODEL

model = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_MODEL
t0 = time.time()
res = run_agent("Which airlines had the highest average delays in July?", os.getenv("GEMINI_API_KEY"), model)
print("\nANSWER:", res.answer)
print("SQL:", res.sql)
print(f"Total {time.time() - t0:.1f}s")
