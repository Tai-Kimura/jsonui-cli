# frozen_string_literal: true

require 'tmpdir'

# A spec file leaves the process as it found it. Around every top-level
# example group (one spec file's describe) this takes the process-wide state
# the tool's code keeps: the working directory, ENV, and every instance and
# class variable of the tool's own modules and classes. After the group it
# names what the group changed and fails there, in the spec that did it.
#
# Why (found in sjui_tools; this is the same guard): a spec that leaves such
# state behind makes whichever spec runs next pass or fail by the seed.
# sjui's build_spec left the include expander's layouts
# root at its own tmp Layouts, and json_to_swiftui_converter_spec,
# state_names_are_unique_spec and the layouts-root spec failed after it on
# some seeds and on some shard layouts ("Include file not found:
# <build_test tmp>/Layouts/part.json"), while each passed alone. An
# order-dependent failure is reported in the victim; this reports it in the
# leaker, every run, whatever the order.
#
# In kjui_tools (ported from rjui with its namespaces and caches) the first
# run named 14 files: ten XML specs left the XML resource resolver's strings
# and colors read from their own projects (xml_builder_spec:
# {"main_view_hello" => "Hello"}), three compose specs the project type map,
# and project_finder_spec, on an order that ran setup_paths last, a
# temporary project_dir; and the emitters' name counters and the stage
# ledger moved in most files, which spec_helper now resets (MANAGED).
#
# What is not a leak: a cache a module fills on first use from the tool's
# own files (the attribute definitions, the synonym table) — the same value
# whichever spec fills it. Those are listed in CACHES with why; a new one is
# added there, with its reason, never to make a real leak pass. A value that
# names a temporary directory is a leak even in a listed cache. A variable
# that is nil is the same as one never set (what an attr_accessor or `||=`
# reads). A module first loaded during the group (a `require` inside an
# example) sets its load-time defaults then; of its variables only a value
# naming a temporary directory is a leak. What spec_helper resets itself
# (the log level, the stage ledger) is listed in MANAGED.
#
# A spec that has to change such state keeps it and puts it back:
#   before(:context) { @kept = ProcessStateGuard.keep(SomeModule) }
#   after(:context)  { ProcessStateGuard.put_back(@kept) }
module ProcessStateGuard
  NAMESPACES = %w[KjuiTools JsonUIShared JsonUI].freeze
  # Thread.current keys the tool's code sets (lib: `Thread.current[:kjui_…]`).
  THREAD_PREFIXES = %w[kjui_].freeze

  # "Module.@ivar" => why it may be filled by whichever spec runs first.
  CACHES = {
    'JsonUIShared::ComponentAliases.@tables' => 'alias table read from lib/core/attribute_definitions.json, keyed by its path',
    'JsonUIShared::LayoutValidator.@definitions' => 'lib/core/attribute_definitions.json',
    'JsonUIShared::EnumSpelling.@definitions' => 'lib/core/attribute_definitions.json',
    'JsonUIShared::BindFold.@definitions' => 'lib/core/attribute_definitions.json',
    'JsonUIShared::BindFold.@synonyms' => 'lib/core/type_synonyms.json',
    'JsonUIShared::NumericString.@definitions' => 'lib/core/attribute_definitions.json',
    'JsonUIShared::NumericString.@synonyms' => 'lib/core/type_synonyms.json',
    'JsonUIShared::TypeSynonyms.@entries' => 'lib/core/type_synonyms.json, keyed by its path',
    'JsonUIShared::TypeSynonyms.@app_types' => "the tool's own extension converters (lib/compose/components/extensions)",
    'KjuiTools::Core::TypeConverter.@type_mapping' => "lib's type_mapping.json",
    'KjuiTools::Compose::Helpers::FontSpecHelper.@weight_mapping' => 'shared/core/font_weight_mapping.json beside the tool',
    'KjuiTools::Compose::Helpers::FontSpecHelper.@raw_weight_rows' => 'shared/core/font_weight_mapping.json beside the tool',
    'KjuiTools::Compose::Helpers::FontSpecHelper.@css_weight_index' => 'the css column of shared/core/font_weight_mapping.json beside the tool',
    'KjuiTools::Core::AttributeAliasFold.@definitions' => 'lib/core/attribute_definitions.json',
    'KjuiTools::Core::AttributeAliasFold.@by_section' => "the alias maps read from lib/core/attribute_definitions.json, per section",
    'KjuiTools::Compose::Components::CollectionComponent.@content_sized_image_types' => 'lib/core/grid_row_height.json (contentSizedImages)',
    'KjuiTools::Compose::Helpers::ModifierBuilder.@not_applicable_validator' => "the validator the emitter asks for common's notApplicableTo (lib/core/attribute_definitions.json, lib/core/type_synonyms.json)"
  }.freeze

  CACHE_PATTERNS = [].freeze

  # "Module.@ivar" => where spec_helper resets it. Whatever a spec leaves
  # there, the next one does not see it.
  MANAGED = {
    'JsonUI::StageFailures.@entries' => 'the stage ledger, emptied at the start of every spec file',
    'JsonUI::StageFailures.@written' => 'the stage ledger, emptied at the start of every spec file',
    'JsonUI::StageFailures.@blocked_layouts' => 'the stage ledger, emptied at the start of every spec file',
    # The emitters' name counters: a build resets them (ComposeBuilder,
    # reset_counter! for each layout); spec_helper does the same at the start
    # of every spec file, so no file's emitted names start where another's
    # stopped.
    'KjuiTools::Compose::Components::TextComponent.@counter' => 'reset_counter! at the start of every spec file',
    'KjuiTools::Compose::Components::TextFieldComponent.@counter' => 'reset_counter! at the start of every spec file',
    'KjuiTools::Compose::Components::TextViewComponent.@counter' => 'reset_counter! at the start of every spec file',
    'KjuiTools::Compose::Components::ButtonComponent.@counter' => 'reset_counter! at the start of every spec file',
    'KjuiTools::Compose::Components::ButtonComponent.@interaction_names' => 'reset_counter! at the start of every spec file',
    'KjuiTools::Compose::Components::ConstraintLayoutComponent.@counter' => 'reset_counter! at the start of every spec file',
    'KjuiTools::Compose::Helpers::FontSpecHelper.@vars' => 'reset_counter! at the start of every spec file',
    # Per thread: a build sets the first two for each layout before it reads
    # them (ComposeBuilder#build_file, #build_variant_file, begin_layout);
    # the third is one warning per colour for the whole run.
    'Thread.current[:kjui_data_definitions]' => 'emptied at the start of every spec file, as a build sets it per layout',
    'Thread.current[:kjui_string_namespaces]' => 'emptied at the start of every spec file, as a build sets it per layout',
    'Thread.current[:kjui_warned_colors]' => 'emptied at the start of every spec file: a run warns of a colour once',
    'Thread.current[:kjui_cell_layouts]' => 'emptied at the start of every spec file: the cell layouts a build has read'
  }.freeze

  module_function

  def cache?(key)
    CACHES.key?(key) || CACHE_PATTERNS.any? { |re| key.match?(re) }
  end

  def modules
    ObjectSpace.each_object(Module).select do |m|
      name = begin
        m.name
      rescue StandardError
        nil
      end
      name && NAMESPACES.any? { |ns| name == ns || name.start_with?("#{ns}::") }
    end
  end

  def fingerprint(value)
    [value.class, value.hash]
  rescue StandardError
    [value.class, value.object_id]
  end

  # A copy to show later: the variable may be mutated in place.
  def copy(value)
    value.is_a?(Hash) || value.is_a?(Array) || value.is_a?(String) ? value.dup : value
  end

  # Every instance and class variable of `mods`, to put back with put_back.
  def keep(*mods)
    mods.map do |m|
      ivars = m.instance_variables.to_h { |iv| [iv, copy(m.instance_variable_get(iv))] }
      cvars = m.respond_to?(:class_variables) ? m.class_variables(false).to_h { |cv| [cv, copy(m.class_variable_get(cv))] } : {}
      [m, ivars, cvars]
    end
  end

  def put_back(kept)
    kept.each do |m, ivars, cvars|
      (m.instance_variables - ivars.keys).each { |iv| m.remove_instance_variable(iv) }
      ivars.each { |iv, v| m.instance_variable_set(iv, v) }
      cvars.each { |cv, v| m.class_variable_set(cv, v) }
    end
  end

  def snapshot
    state = { 'Dir.pwd' => [String, Dir.pwd], 'ENV' => [Hash, ENV.to_h.hash] }
    values = {}
    loaded = modules
    values[:modules] = loaded.map(&:name)
    loaded.each do |m|
      m.instance_variables.each do |iv|
        key = "#{m.name}.#{iv}"
        value = m.instance_variable_get(iv)
        next if value.nil?

        values[key] = copy(value)
        state[key] = fingerprint(value)
      end
      next unless m.respond_to?(:class_variables)

      m.class_variables(false).each do |cv|
        key = "#{m.name}.#{cv}"
        value = m.class_variable_get(cv)
        next if value.nil?

        values[key] = copy(value)
        state[key] = fingerprint(value)
      end
    end
    thread_keys.each do |name|
      value = Thread.current[name]
      next if value.nil? || (value.respond_to?(:empty?) && value.empty?)

      key = thread_key(name)
      values[key] = copy(value)
      state[key] = fingerprint(value)
    end
    [state, values]
  end

  # The tool keeps some state per thread, not in a module: what the layout
  # being built declares (ResourceResolver.data_definitions), its strings
  # sections, the colours already warned of. A value there outlived the
  # build that set it, and the guard did not look: a_bound_value_slot's and
  # a_bound_name_slot's builds left `v` declared with a default, and
  # a_bound_number's shadow, which reads `v` as undeclared, wrote
  # `data.v.dp` on seed 41884 and passed alone. Empty reads as unset — every
  # reader does `|| {}`.
  def thread_keys
    Thread.current.keys.select { |name| name.to_s.start_with?(*THREAD_PREFIXES) }
  end

  def thread_key(name)
    "Thread.current[:#{name}]"
  end

  def tmp_path?(value)
    text = begin
      value.inspect
    rescue StandardError
      ''
    end
    [Dir.tmpdir, File.realpath(Dir.tmpdir)].uniq.any? { |t| text.include?(t) }
  end

  def show(value)
    text = begin
      value.inspect
    rescue StandardError => e
      "<#{e.class}>"
    end
    text.length > 160 ? "#{text[0, 150]}…" : text
  end

  # What the group changed: [key, before, after] for each.
  def changes(before, after)
    (before_state, before_values) = before
    (after_state, after_values) = after
    loaded_before = before_values[:modules]
    (before_state.keys | after_state.keys).sort.map do |key|
      next if before_state[key] == after_state[key]

      next if MANAGED.key?(key)

      owner = key.split('.').first
      next if !key.start_with?('Thread.current[') && key.include?('.') &&
              !loaded_before.include?(owner) && !tmp_path?(after_values[key])

      is_new = !before_state.key?(key)
      # A listed cache may be filled, refilled or emptied (it reloads from
      # the same files) — unless it now names a temporary directory.
      next if cache?(key) && !(after_state.key?(key) && tmp_path?(after_values[key]))

      shown_before = is_new ? '(unset)' : show(before_values.fetch(key, before_state[key]))
      shown_after = after_state.key?(key) ? show(after_values.fetch(key, after_state[key])) : '(unset)'
      [key, shown_before, shown_after]
    end.compact
  end
end

RSpec.configure do |config|
  config.before(:context) do
    @process_state_before = ProcessStateGuard.snapshot if self.class.superclass == RSpec::Core::ExampleGroup
  end

  config.after(:context) do
    next unless @process_state_before

    found = ProcessStateGuard.changes(@process_state_before, ProcessStateGuard.snapshot)
    next if found.empty?

    lines = found.map { |key, was, now| "  #{key}: #{was} -> #{now}" }
    message = "#{self.class.metadata[:file_path]} left process-wide state changed (restore it in the spec " \
              "that changes it; a cache filled from the tool's own files goes in ProcessStateGuard::CACHES):\n" \
              "#{lines.join("\n")}"
    if (report = ENV['PROCESS_STATE_GUARD_REPORT'])
      File.open(report, 'a') { |f| f.puts(message) }
    else
      raise message
    end
  end
end
