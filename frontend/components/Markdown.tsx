"use client";

import ReactMarkdown from "react-markdown";
import rehypeKatex from "rehype-katex";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";

function normalizeMathDelimiters(text: string) {
  // Preserve fenced and inline code while accepting traditional LaTeX delimiters.
  return text.replace(
    /(^ {0,3}(`{3,}|~{3,})[^\n]*\n[\s\S]*?(?:^ {0,3}\2[ \t]*(?=\n|$)|(?![\s\S]))|(`+)[^\n]*?\3)|\\\[([\s\S]+?)\\\]|\\\(([^\n]+?)\\\)|^[ \t]*\$\$([^\n$]+?)\$\$[ \t]*$/gm,
    (matched, code, _fence, _backticks, display, inline, dollarDisplay) => {
      if (code) return matched;
      const block = display ?? dollarDisplay;
      if (block !== undefined) return `\n\n$$\n${block.trim()}\n$$\n\n`;
      return `$${inline}$`;
    },
  );
}

export function Markdown({ children, className = "" }: { children: string; className?: string }) {
  return (
    <div className={`md ${className}`}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm, remarkMath]}
        rehypePlugins={[rehypeKatex]}
      >
        {normalizeMathDelimiters(children)}
      </ReactMarkdown>
    </div>
  );
}

export function MathText({ children, className = "" }: { children?: string | null; className?: string }) {
  const text = children ?? "";
  if (/(^|[^\\])\$[^\n]+\$|\\[(\[]|\$\$/.test(text)) {
    return <Markdown className={`min-w-0 math-content ${className}`}>{text}</Markdown>;
  }
  return <div className={className}>{text}</div>;
}
