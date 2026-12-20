import shutil
import subprocess
from pathlib import Path

import pytest

# Run the reader's own comparison code. A confident match works in either direction.
# An empty list leaves only the paragraph lit wherever the pointer rests.
WEB = Path(__file__).parent.parent / "web"
CHECK = """
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { transpileModule } = require("typescript");
const compilerOptions = { module: "commonjs", target: "es2022" };
const moduleText = readFileSync("src/sentences.ts", "utf8");
const reader = {};
new Function("exports", transpileModule(moduleText, { compilerOptions }).outputText)(reader);

function pairs(source, translation) {
  return reader.sentencePairs(source, translation).map(pair => [
    [...source].slice(pair.source.start, pair.source.end).join(""),
    [...translation].slice(pair.translation.start, pair.translation.end).join(""),
  ]);
}

function paragraph(source, translation) {
  assert.deepEqual(pairs(source, translation), [], source);
  assert.deepEqual(pairs(translation, source), [], translation);
}

// A split followed by a join preserves the count. The second sentence says nothing about ice.
paragraph("The sun rose, and the ice melted. Water flowed. Grass grew.",
          "太阳升起。冰融化了。水流动\N{FULLWIDTH COMMA}草生长。");
paragraph("We stopped. The pilot rested. We left.", "我们停下。我们离开。");
paragraph("Red, blue, white and green.", "红色。蓝色。白色。绿色。");
// The two possible ways of joining adjacent sentences are equally good.
paragraph("Red. Tan. Sky.", "红色。天蓝。");
paragraph("The morning shift leaves at seven. The night shift starts later.",
          "走。夜班开始得更晚一些\N{FULLWIDTH COMMA}旅客会在车站等候。");
paragraph("It was 12. Now it is 85.", "现在是85。此前是12。");
paragraph("Line A is open. Line B is closed.", "乙线关闭。甲线开放。");
paragraph("What?! Really?", "什么\uff1f\uff01真的吗\uff1f");

assert.deepEqual(pairs("Rain fell. Passengers ran for cover. It stopped.",
                       "下雨了。乘客们跑去躲雨了。雨停了。"), [
  ["Rain fell.", "下雨了。"], ["Passengers ran for cover.", "乘客们跑去躲雨了。"],
  ["It stopped.", "雨停了。"],
]);
const split = "Roses are red, violets are blue and grass is green.";
const three = "玫瑰是红的。紫罗兰是蓝的。草是绿的。";
assert.deepEqual(pairs(split + " Snow fell.", three + "下雪了。"),
                 [[split, three], ["Snow fell.", "下雪了。"]]);
assert.deepEqual(pairs(three + "下雪了。", split + " Snow fell."),
                 [[three, split], ["下雪了。", "Snow fell."]]);
"""


def test_uncertain_sentence_matches_leave_the_whole_pdf_paragraph_lit() -> None:
    node = shutil.which("node")
    if node is None or not (WEB / "node_modules" / "typescript").exists():
        pytest.skip("node or the app's own packages not found: run make install")
    result = subprocess.run([node, "-e", CHECK], cwd=WEB, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
