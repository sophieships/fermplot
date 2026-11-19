import { describe, expect, it } from 'vitest';
import { compileTemplate, type FileNameMatcher } from '../file-name-template';

function matcher(template: string): FileNameMatcher {
  const compiled = compileTemplate(template);
  if (typeof compiled === 'string') throw new Error(compiled);
  return compiled;
}

describe('compileTemplate', () => {
  it('reads the run from a name the template fits', () => {
    const match = matcher('{run}_{skip}.csv');
    expect(match('F12_2026-03-01.csv')).toBe('F12');
    expect(match('F12_.csv')).toBe('F12');
    expect(matcher('{skip}-{run}.xlsx')('export-B7.xlsx')).toBe('B7');
    expect(matcher('{run}')('Fermenter 3.csv')).toBe('Fermenter 3.csv');
  });

  it('fits nothing a literal part or the run is missing from', () => {
    const match = matcher('{run}_{skip}.csv');
    expect(match('F12-2026.csv')).toBeNull();
    expect(match('F12_2026.xlsx')).toBeNull();
    expect(match('_2026.csv')).toBeNull();
    expect(match('')).toBeNull();
  });

  it('matches regular-expression characters only as themselves', () => {
    const match = matcher('[a+b]^{run}$(.*)?.csv');
    expect(match('[a+b]^R1$(.*)?.csv')).toBe('R1');
    expect(match('aab^R1$x.csv')).toBeNull();
    expect(match('[a+b]^R1$(..)?.csv')).toBeNull();
    expect(matcher('{run}.{skip}')('R1xcsv')).toBeNull();
  });

  it('fits no name whose run it could read in two ways', () => {
    const match = matcher('{run}_{skip}');
    expect(match('F1_A_B')).toBeNull();
    expect(match('F1_A')).toBe('F1');
    expect(matcher('{skip}_{run}_{skip}')('a_F1_b')).toBe('F1');
    expect(matcher('{skip}_{run}_{skip}')('a_F1_b_c')).toBeNull();
  });

  it('says why a template cannot compile', () => {
    expect(compileTemplate('{skip}.csv')).toBe('Use {run} exactly once.');
    expect(compileTemplate('{run}_{run}')).toBe('Use {run} exactly once.');
    expect(compileTemplate('{run}{skip}')).toBe('Put text between two placeholders.');
    expect(compileTemplate('{vessel}_{run}')).toBe('{vessel} is not a placeholder.');
  });
});
