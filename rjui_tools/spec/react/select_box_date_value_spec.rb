# frozen_string_literal: true

require_relative '../spec_helper'
require 'json'
require 'open3'
require 'tmpdir'
require_relative '../support/typescript_compiler'
require 'cli/commands/build_command'
require 'react/converters/select_box_converter'

# The value of a date SelectBox (selectItemType Date) is fixed by
# datePickerMode on every platform — date "yyyy-MM-dd", time "HH:mm",
# dateAndTime "yyyy-MM-dd HH:mm" — apart from dateStringFormat, which shapes a
# label only; reading tries the fixed pattern first, then dateStringFormat
# (ticket 2026-12-13-sjui-selectbox-time-value-is-display-text). The cases are
# shared/core/select_box_date_value_vectors.json, byte for byte the copy
# SwiftJsonUI and KotlinJsonUI test against. Here they run through the helper
# `rjui build` emits (generated/dateFormat), in node.
RSpec.describe 'rjui: the date SelectBox value (shared vectors)' do
  VECTORS_PATH = File.expand_path('../../../shared/core/select_box_date_value_vectors.json', __dir__)
  INPUT_TYPE = { 'date' => 'date', 'time' => 'time', 'dateAndTime' => 'datetime-local' }.freeze

  let(:vectors) { JSON.parse(File.read(VECTORS_PATH)) }

  def helper(typescript: false)
    Dir.mktmpdir('rjui_date_value') do |dir|
      command = RjuiTools::CLI::Commands::BuildCommand.allocate
      command.instance_variable_set(:@config, { 'generated_directory' => dir, 'typescript' => typescript })
      allow(RjuiTools::Core::Logger).to receive(:success)
      allow(RjuiTools::Core::Logger).to receive(:info)
      command.send(:emit_date_format_helper)
      File.read(File.join(dir, "dateFormat.#{typescript ? 'ts' : 'js'}"))
    end
  end

  # The input's ISO for a vector's parts: what <input type=…> would report.
  def iso_of(mode, parts)
    year, month, day, hour, minute = parts
    date = format('%04d-%02d-%02d', year, month, day) if year
    time = format('%02d:%02d', hour, minute) if hour
    case mode
    when 'time' then time
    when 'dateAndTime' then "#{date}T#{time}"
    else date
    end
  end

  # Runs every format and parse row through the helper under `env`, and
  # returns { 'format' => [...], 'parse' => [...] } as node computed them.
  def run_helper(env)
    skip 'node is not on PATH' unless system('which node > /dev/null 2>&1')
    Dir.mktmpdir('rjui_date_value_run') do |dir|
      File.write(File.join(dir, 'dateFormat.mjs'), helper)
      calls = {
        'format' => vectors['format'].map { |row| [iso_of(row['mode'], row['parts']), INPUT_TYPE.fetch(row['mode'])] },
        'parse' => vectors['parse'].map { |row| [row['text'], INPUT_TYPE.fetch(row['mode']), row['dateStringFormat']] },
        'bounds' => vectors['bounds'].map { |row| [row['text'], INPUT_TYPE.fetch(row['mode']), row['dateStringFormat']] },
        'timeBounds' => vectors['timeBounds'].map { |row| [row['pick'], row['minimumDate'], row['maximumDate']] }
      }
      File.write(File.join(dir, 'calls.json'), JSON.generate(calls))
      File.write(File.join(dir, 'run.mjs'), <<~JS)
        import { clampTimeValue, formatDateValue, timeBoundValue, toIsoDateValue } from './dateFormat.mjs';
        import { readFileSync } from 'node:fs';
        const calls = JSON.parse(readFileSync(new URL('./calls.json', import.meta.url), 'utf8'));
        console.log(JSON.stringify({
          format: calls.format.map(([iso, type]) => formatDateValue(iso, type)),
          parse: calls.parse.map(([text, type, fmt]) => toIsoDateValue(text, type, fmt)),
          bounds: calls.bounds.map(([text, type, fmt]) => toIsoDateValue(text, type, fmt)),
          // What the input reports for the pick, then where the value lands.
          timeBounds: calls.timeBounds.map(([pick, min, max]) => ({
            value: clampTimeValue(formatDateValue(pick, 'time'), min, max),
            min: timeBoundValue('min', min, max) ?? null,
            max: timeBoundValue('max', min, max) ?? null,
          })),
        }));
      JS
      out, status = Open3.capture2e(env, 'node', File.join(dir, 'run.mjs'))
      expect(status).to be_success, out
      JSON.parse(out)
    end
  end

  it 'names the three modes the helper converts' do
    expect(vectors['patterns']).to eq('date' => 'yyyy-MM-dd', 'time' => 'HH:mm', 'dateAndTime' => 'yyyy-MM-dd HH:mm')
    expect(vectors['format'].map { |r| r['mode'] }.uniq).to match_array(INPUT_TYPE.keys)
    expect(vectors['parse'].map { |r| r['mode'] }.uniq).to match_array(INPUT_TYPE.keys)
    expect(vectors['bounds'].map { |r| r['mode'] }.uniq).to match_array(INPUT_TYPE.keys)
  end

  it 'reports every format row as its value, dateStringFormat or not' do
    got = run_helper({})['format']
    vectors['format'].each_with_index do |row, i|
      expect(got[i]).to eq(row['value']), "format row #{i}: #{row.inspect}"
    end
  end

  # parse: the fields the row names (compare), as the input's ISO; a row with
  # no parts reads as nothing (''), which the input shows empty.
  it 'reads every parse row: the fixed pattern first, then dateStringFormat' do
    got = run_helper({})['parse']
    vectors['parse'].each_with_index do |row, i|
      expected = row['parts'] ? iso_of(row['mode'], row['parts']) : ''
      expect(got[i]).to eq(expected), "parse row #{i}: #{row.inspect}"
    end
  end

  # bounds: minimumDate / maximumDate, which the input takes as min / max
  # through the same toIsoDateValue (select_box_converter.rb date_bound_attr);
  # a row with no parts reads as '' — no bound.
  it 'reads every bounds row as min / max: the fixed pattern first, then dateStringFormat' do
    got = run_helper({})['bounds']
    vectors['bounds'].each_with_index do |row, i|
      expected = row['parts'] ? iso_of(row['mode'], row['parts']) : ''
      expect(got[i]).to eq(expected), "bounds row #{i}: #{row.inspect}"
    end
  end

  it 'hands min and max to toIsoDateValue with the mode and dateStringFormat a bounds row names' do
    vectors['bounds'].each do |row|
      extra = { 'datePickerMode' => row['mode'], 'minimumDate' => row['text'], 'maximumDate' => '@{until}' }
      extra['dateStringFormat'] = row['dateStringFormat'] if row['dateStringFormat']
      jsx = RjuiTools::React::Converters::SelectBoxConverter.new(
        { 'type' => 'SelectBox', 'id' => 'when', 'selectItemType' => 'Date' }.merge(extra), {}
      ).convert
      format = row['dateStringFormat'] && "'#{row['dateStringFormat']}'"
      if row['mode'] == 'time'
        # a time field's bounds go through timeBoundValue (timeBounds below),
        # read the same way: toIsoDateValue with dateStringFormat second.
        args = ["'#{row['text']}'", 'data.until', format].compact.join(', ')
        expect(jsx).to include("min={timeBoundValue('min', #{args})}"), row.inspect
        expect(jsx).to include("max={timeBoundValue('max', #{args})}"), row.inspect
      else
        tail = ["'#{INPUT_TYPE.fetch(row['mode'])}'", format].compact.join(', ')
        expect(jsx).to include("min={toIsoDateValue('#{row['text']}', #{tail})}"), row.inspect
        expect(jsx).to include("max={toIsoDateValue(data.until, #{tail})}"), row.inspect
      end
    end
  end

  # timeBounds: a time field's bounds in effect. The value onValueChange
  # receives lands on the nearer end (the browser's min / max only mark a
  # typed time :invalid); the min / max attributes are the bounds as written,
  # and none for a range over midnight, which <input type="time"> would
  # otherwise apply as one.
  it 'lands every timeBounds pick where the row says, and sets min / max only when a range applies' do
    got = run_helper({})['timeBounds']
    vectors['timeBounds'].each_with_index do |row, i|
      low = row['minimumDate']
      high = row['maximumDate']
      over_midnight = low && high && low > high
      expect(got[i]['value']).to eq(row['value']), "timeBounds row #{i}: #{row.inspect}"
      expect(got[i]['min']).to eq(over_midnight ? nil : low), "timeBounds row #{i} min: #{row.inspect}"
      expect(got[i]['max']).to eq(over_midnight ? nil : high), "timeBounds row #{i} max: #{row.inspect}"
    end
  end

  it 'emits a bounded time input through timeBoundValue and clampTimeValue, with each row\'s bounds' do
    vectors['timeBounds'].each do |row|
      extra = { 'datePickerMode' => 'time', 'selectedDate' => '@{at}' }
      extra['minimumDate'] = row['minimumDate'] if row['minimumDate']
      extra['maximumDate'] = row['maximumDate'] if row['maximumDate']
      jsx = RjuiTools::React::Converters::SelectBoxConverter.new(
        { 'type' => 'SelectBox', 'id' => 'when', 'selectItemType' => 'Date' }.merge(extra), {}
      ).convert
      args = [row['minimumDate'], row['maximumDate']].map { |v| v ? "'#{v}'" : 'undefined' }.join(', ')
      expect(jsx).to include("min={timeBoundValue('min', #{args})}"), row.inspect
      expect(jsx).to include("max={timeBoundValue('max', #{args})}"), row.inspect
      expect(jsx).to include("data.onAtChange?.(clampTimeValue(formatDateValue(e.target.value, 'time'), #{args}))"), row.inspect
    end
    # date and dateAndTime keep their bounds as they were; a time field with
    # none is not clamped.
    date = RjuiTools::React::Converters::SelectBoxConverter.new(
      { 'type' => 'SelectBox', 'id' => 'when', 'selectItemType' => 'Date', 'minimumDate' => '2026-01-31' }, {}
    ).convert
    expect(date).to include("min={toIsoDateValue('2026-01-31', 'date')}")
    expect(date).not_to include('timeBoundValue')
    free = RjuiTools::React::Converters::SelectBoxConverter.new(
      { 'type' => 'SelectBox', 'id' => 'when', 'selectItemType' => 'Date', 'datePickerMode' => 'time', 'selectedDate' => '@{at}' }, {}
    ).convert
    expect(free).not_to include('clampTimeValue')
    expect(free).not_to include(' min=')
  end

  # The value is digits in fixed places, so no locale, time zone or 12-hour
  # clock of the machine reaches it: the same answers under each.
  it 'gives the same answers in ja, en and a 12-hour locale and another time zone' do
    base = run_helper({ 'LANG' => 'C', 'LC_ALL' => 'C', 'TZ' => 'UTC' })
    [
      { 'LANG' => 'ja_JP.UTF-8', 'LC_ALL' => 'ja_JP.UTF-8', 'TZ' => 'Asia/Tokyo' },
      { 'LANG' => 'en_US.UTF-8', 'LC_ALL' => 'en_US.UTF-8', 'TZ' => 'America/Los_Angeles' },
      { 'LANG' => 'en_AU.UTF-8', 'LC_ALL' => 'en_AU.UTF-8', 'TZ' => 'Australia/Adelaide' }
    ].each do |env|
      expect(run_helper(env)).to eq(base), env.inspect
    end
  end

  # Edges the vectors do not list, kept to the helper's own reading.
  it 'drops what is not a date, and reads the ISO a ViewModel may still hold' do
    skip 'node is not on PATH' unless system('which node > /dev/null 2>&1')
    Dir.mktmpdir('rjui_date_value_edges') do |dir|
      File.write(File.join(dir, 'dateFormat.mjs'), helper)
      File.write(File.join(dir, 'run.mjs'), <<~JS)
        import { formatDateValue as f, toIsoDateValue as t } from './dateFormat.mjs';
        console.log(JSON.stringify([
          t('2026-12-13T02:00', 'datetime-local'),
          t('2026-02-30', 'date'),
          t('24:00', 'time'),
          t('2:00 PM', 'time', 'h:mm a'),
          t('12:05 AM', 'time', 'h:mm a'),
          t('2026-12-13', 'date', "yyyy'年'MM'月'dd'日'"),
          t('2026年12月13日', 'date', "yyyy'年'MM'月'dd'日'"),
          f('14:05:30', 'time'),
          f('2026-12-13 02:00', 'datetime-local'),
          f(null, 'date'),
          t(undefined, 'time'),
        ]));
      JS
      out, status = Open3.capture2e('node', File.join(dir, 'run.mjs'))
      expect(status).to be_success, out
      expect(JSON.parse(out)).to eq(['2026-12-13T02:00', '', '', '14:00', '00:05', '2026-12-13', '2026-12-13',
                                     '14:05', '', '', ''])
    end
  end

  # The bounded time input itself, as the converter emits it, under tsc
  # --strict against the helper's declared signatures: an over-midnight row,
  # a one-sided one and a bound one with a dateStringFormat.
  it 'the emitted time input type-checks against the helpers' do
    ambient = <<~TS
      declare namespace JSX {
        interface IntrinsicElements {
          input: { [attr: string]: unknown; onChange?: (e: { target: HTMLInputElement }) => void;
                   onClick?: (e: { currentTarget: HTMLInputElement }) => void;
                   onFocus?: (e: { currentTarget: HTMLInputElement }) => void };
        }
      }
      declare const data: { at: string; until: string; onAtChange?: (v: string) => void };
      declare function toIsoDateValue(value: string | null | undefined, inputType: string, displayFormat?: string | null): string;
      declare function formatDateValue(iso: string | null | undefined, inputType: string): string;
      declare function timeBoundValue(side: 'min' | 'max', min: string | null | undefined, max: string | null | undefined, displayFormat?: string | null): string | undefined;
      declare function clampTimeValue(value: string, min: string | null | undefined, max: string | null | undefined, displayFormat?: string | null): string;
    TS
    [{ 'minimumDate' => '23:00', 'maximumDate' => '01:00' },
     { 'maximumDate' => '@{until}' },
     { 'minimumDate' => '22:00', 'maximumDate' => '@{until}', 'dateStringFormat' => 'H:mm' }].each do |bounds|
      jsx = RjuiTools::React::Converters::SelectBoxConverter.new(
        { 'type' => 'SelectBox', 'id' => 'when', 'selectItemType' => 'Date', 'datePickerMode' => 'time',
          'selectedDate' => '@{at}' }.merge(bounds), {}
      ).convert
      expect("export const Emitted = (): JSX.Element => (\n#{jsx}\n);\n").to compile_as_typescript.with_ambient(ambient)
    end
  end

  it 'type-checks' do
    if (reason = TypeScriptCompiler.unavailable_reason)
      skip reason
    end
    Dir.mktmpdir('rjui_date_value_tsc') do |dir|
      File.write(File.join(dir, 'dateFormat.ts'), helper(typescript: true))
      out, status = Open3.capture2e(TypeScriptCompiler.tsc_path, '--strict', '--noEmit', '--lib', 'es2020,dom',
                                    File.join(dir, 'dateFormat.ts'))
      expect(status).to be_success, out
    end
  end
end
