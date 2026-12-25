// The lesson pass: a request that went wrong leaves one "Lesson: When …" fact. Run: npm test
import assert from 'node:assert/strict';
import { LESSON_ERRORS, LESSON_PREFIX, lessonInput, lessonPrompt, parseLesson, wantsLesson } from '../brain.mjs';

// When it runs
assert.equal(wantsLesson({ corrected: true }), true, 'they said it was wrong');
assert.equal(wantsLesson({ errors: LESSON_ERRORS }), true, 'several tools failed');
assert.equal(wantsLesson({ errors: 1 }), false, 'one failed tool is normal');
assert.equal(wantsLesson({ corrected: true, system: true }), false, 'not for system turns');
assert.equal(wantsLesson({ corrected: true, aborted: true }), false, 'not for stopped requests');

// What is kept
assert.equal(parseLesson('{"lesson": "When Aakash asks to run tests in jarvis, use npm test in tauri/sidecar, not the repo root."}'),
  `${LESSON_PREFIX}When Aakash asks to run tests in jarvis, use npm test in tauri/sidecar, not the repo root.`);
assert.equal(parseLesson('```json\n{"lesson": "Lesson: When a page needs login, ask before typing anything."}\n```'), `${LESSON_PREFIX}When a page needs login, ask before typing anything.`, 'fences and a doubled prefix are dropped');
assert.equal(parseLesson('{"lesson": null}'), null);
assert.equal(parseLesson('{"lesson": "Be more careful."}'), null, 'must start with When');
assert.equal(parseLesson(`{"lesson": "When paying, use card 4111 1111 1111 1111 for the store."}`), null, 'no card numbers');
assert.equal(parseLesson(`{"lesson": "When ${'x'.repeat(300)}"}`), null, 'short');
assert.throws(() => parseLesson('no json'));

// The prompt and input carry what's needed
assert.match(lessonPrompt('Aakash'), /"lesson": null/);
const input = lessonInput({ turns: 'Aakash: open the file', correction: "no that's wrong", lessons: ['When x, y.'] });
assert.match(input, /Lessons already kept:\n- When x, y\./);
assert.match(input, /What they said next: no that's wrong/);

console.log('lesson tests: passed');
