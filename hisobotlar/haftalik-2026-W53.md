# AI/ML: haftalik top 10 — 2026, 53-hafta

1. [Dedicated cryptanalysis safeguards for Gemini](https://deepmind.google/blog/dedicated-cryptanalysis-safeguards-for-gemini/) · *Google DeepMind, Hacker News* — 183 ball · 223 izoh
   - Modern cryptography underpins the security of the internet, protecting everything from private communications and financial systems to software updates and cloud infrastructure.
   - In particular, defenders engaging in cybersecurity work can still use Gemini to port their code to post-quantum cryptography and to secure their software with cryptographic libraries.
   - When it comes to academic research, Gemini continues to support educational and textbook study of cryptography and cryptanalysis algorithms.
2. [Anthropic removes Claude feature that silently scanned your devices](https://www.theverge.com/ai-artificial-intelligence/1063167/anthropic-claude-umber-finch-module-device-scanner) · *The Verge, Hacker News* — 667 ball · 265 izoh
   - Anthropic has removed an intrusive module from the Claude Desktop app that was used to silently gather information about some users’ devices, following backlash that described the inspection feature as “spyware.
   - In an updated Claude Support article , Anthropic said the module was a “fraud prevention test” that ran between December 15th and December 27th on fewer than 10 percent of Free, Pro, Max, and Ultra accounts.
   - The company said the test “did not read your chats, documents, or anything you typed,” and that it was introduced after detecting a spike in account abuse, including fake accounts being created and then sold to users who don’t live in regions that support Claude Desktop, or have previously been banned from the service.
3. [Marlin-4B, 2.6 GB model beating Mistral 24B and Gemma 12B at 115T/s](https://github.com/simeronAI/marlin) · *Hacker News, GitHub* — 603 ball · 168 izoh
   - Marlin ( marlin-kv ) is the official PyTorch library, evaluation suite, and open-weight model family for Marlin: Recurrent KV Memory for Looped Language Models by Konstantinos Sarantinos and Gregory Sarantinos (Simeron Technologies).
   - Marlin-4B (2.6 GB, trained on Qwen3.5-4B): 66.0% 6-exam average at 114.9 tok/s on Apple M4 Max, beating 11 open models from 3B to 24B (Mistral Small 3.2 24B, Phi-4 14B, Gemma 3 12B, Qwen3-8B, base Qwen3.5-4B, Llama 3.1 8B).
   - Marlin-9B (5.3 GB, trained on Qwen3.5-9B): Drop-in k=1 weights reaching 62.1% GPQA Diamond (+12.6 pp vs. base 9B), 90.8% HumanEval, and 93.2% GSM8K at 2.6x faster decode.
4. [River-1-Base: 2.66T-parameter open-weight model](https://river.ai/river-1-base) · *Hacker News* — 1072 ball · 263 izoh
   - Today we are releasing River-1-Base , a 2.66-trillion-parameter open-weight foundation model that activates 52.8B parameters per token (50× sparsity) with a native 1M-token context .
   - Built end-to-end by a team of 4 in ~60 days on NVIDIA GB300 GPUs at unprecedented training efficiency (57% MFU) , River-1-Base outperforms base and post-trained models built with 2× to 10× more pretraining compute.
   - Every transformer layer routes across 1,536 fine-grained experts with only 16 active per token , paired with Engram conditional memory , reaching 2.66T total parameters at 52.8B active per token (50.4× sparsity) , the highest sparsity of any public autoregressive foundation model.
5. [Grok 5](https://spacexsi.com/news/grok-5) · *Hacker News* — 1202 ball · 837 izoh
   - We’re launching Grok 5 in beta, our new frontier model for coding, engineering, and knowledge work.
   - On real world SpaceX and Tesla engineering benchmarks, Grok 5 exceeds all publicly available models.
   - Benchmarks like Artificial Analysis place Grok 5 as one of the strongest models.
6. [Grok 5 and River-1-Base](https://simonwillison.net/2026/Dec/31/grok-5-river-1/) · *Simon Willison, Hacker News* — 119 ball · 36 izoh
   - Their score of 60 is 25 points higher than SpaceX’s previous strongest model, Grok 4.7.
   - During Grok 5’s training, the median rack ran at 86% of its rated power and our next model is already running at 91%.
   - This is Grok 5 and River-1-Base by Simon Willison, posted on 31st December 2026 .
7. [andrew-babo/gflow4ai: GFlow for AI Agents — a free, open-source Windows studio that lets Claude, ChatGPT, Cursor or any MCP/REST…](https://github.com/andrew-babo/gflow4ai) · *GitHub* — ★ 2172 · TypeScript
   - GFlow4AI is a free, open-source Windows app that turns your own Google Flow accounts into a creative studio — a prompt box, a durable queue and a local library — and lets Claude, ChatGPT, Cursor or any MCP or REST agent make images and videos with it.
   - The request becomes a job in a queue that survives restarts; a free profile picks it up, GFlow4AI creates it in Google Flow through that profile's real Chrome, and the finished image or video is downloaded into a library on your disk.
   - Windows 10 / 11 x64 with Google Chrome installed: run the installer from the download page .
8. [Anthropic says it ‘unintentionally’ sent chat and location data to a third party](https://www.theverge.com/ai-artificial-intelligence/1063985/anthropic-claude-chat-location-data-sift) · *The Verge, Hacker News* — 57 ball · 12 izoh
   - Claude’s apps sent chat titles to Sift for more than two years.
   - Anthropic said it “unintentionally” sent Claude chat titles and location data to the third-party fraud prevention platform, Sift, for more than two years.
   - Around the same time, users found that the Claude app sends information to Sift, a company that Anthropic uses to detect fake accounts and fraud.
9. [GWM-Elysium-v1: Towards Agent-Driven World Models for Real-Time Omni Streaming Interaction](https://huggingface.co/papers/2612.45408) · *HF Papers* — 341 ovoz · maqola
   - Real-time interactive world modeling requires reasoning about how the world evolves and rendering these changes with rich audiovisual detail while maintaining consistency across interactions. Bridging this gap between intelligent planning and continuous generation remains a…
10. [When Models Prefer What Humans Strongly Reject: Revision in Open-Ended Domains](https://arxiv.org/abs/2612.40127) · *arXiv* — 136 ball · 48 izoh (HN)
   - AI systems increasingly use frontier language models both to improve an answer and to judge whether it improved.
   - We introduce SlopBench, a stress test for this failure mode in open-ended conceptual domains, where no binary verifier can determine whether a revision improved the answer.
   - SlopBench shows that whole-essay critique-revision can create a powerful improvement signal for frontier model judges even as blinded humans overwhelmingly judge the resulting writing far worse and less useful.
