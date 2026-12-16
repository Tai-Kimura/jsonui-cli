# frozen_string_literal: true

require 'json'

module JsonUIShared
  # A decimal string on a number-typed attribute is the number it spells
  # (ticket jui-string-number-attributes-read-as-numbers, 2.6.18): `"1.5"`
  # draws as 1.5, `"2"` as 2, on every platform. An attribute is in scope when
  # its declaration — the component's own, else common — has `number` in its
  # type and does not say `stringIsLiteral: true` (fontWeight: "600" and
  # "bold" are names there, not numbers). Only PATTERN reads: no trimming, no
  # exponent, no NaN / Infinity, no leading `.` or `+`, no suffix; any other
  # string stays as written (validate names it). A binding "@{...}" never
  # matches.
  #
  # The one rule every reader follows: the kjui / sjui / rjui codegen at their
  # component dispatch (next to BindFold), the validator's warning, the
  # attr-bindings generators' AttrCoerce.number, SwiftJsonUI and
  # KotlinJsonUI's JsonUINumber.parse. shared/core/numeric_string_vectors.json
  # holds the cases.
  #
  # Canonical in shared/core; each tool's lib/core holds a byte-identical copy
  # (shared_core_mirror_spec), next to the attribute_definitions.json and
  # type_synonyms.json it reads.
  module NumericString
    module_function

    PATTERN = /\A-?[0-9]+(\.[0-9]+)?\z/

    # The number a decimal string spells (an Integer when it has no fraction
    # part, else a Float), or nil for anything else.
    def read(value)
      return nil unless value.is_a?(String)

      match = PATTERN.match(value)
      return nil unless match

      match[1] ? Float(value) : Integer(value, 10)
    end

    # A declaration whose strings are read as numbers.
    def in_scope?(definition)
      return false unless definition.is_a?(Hash)
      return false if definition['stringIsLiteral'] == true

      Array(definition['type']).include?('number')
    end

    # The declaration `attribute` has on a node of `type`: the type's own (as
    # written, else its type-synonym's canonical section, else the section
    # its `_alias_of` names), else common's.
    def definition_for(type, attribute)
      section = type.is_a?(String) ? (definitions[type] || definitions[synonyms.dig(type, 'canonical')]) : nil
      if section.is_a?(Hash)
        own = section[attribute]
        aliased = definitions[section['_alias_of']] if section['_alias_of'].is_a?(String)
        own = aliased[attribute] if !own.is_a?(Hash) && aliased.is_a?(Hash)
        return own if own.is_a?(Hash)
      end

      common = definitions['common']
      common.is_a?(Hash) && common[attribute].is_a?(Hash) ? common[attribute] : nil
    end

    # The node with its in-scope decimal strings read as numbers — a single
    # value, the items of an array value (paddings ["8", "16"]), the declared
    # properties of an object or an array's objects, and the same attributes
    # inside its `responsive` overrides; the same object when there is nothing
    # to read.
    def fold(node, type = nil)
      return node unless node.is_a?(Hash)

      type ||= node['type']
      changed = nil
      node.each do |attribute, value|
        folded = attribute == 'responsive' ? fold_responsive(value, type) : fold_value(type, attribute, value)
        next if folded.equal?(value)

        changed ||= node.dup
        changed[attribute] = folded
      end
      changed || node
    end

    def fold_value(type, attribute, value)
      fold_declared(definition_for(type, attribute), value)
    end

    # A value against its declaration: a decimal string (or array item) read
    # when the declaration is in scope; an object folded against its declared
    # `properties`, an array's objects against its `items` (tabs[].badge).
    def fold_declared(definition, value)
      return value unless definition.is_a?(Hash)

      case value
      when String
        in_scope?(definition) ? (read(value) || value) : value
      when Hash
        fold_object(value, definition['properties'])
      when Array
        fold_array(definition, value)
      else
        value
      end
    end

    def fold_array(definition, value)
      items = definition['items']
      folded = value.map do |item|
        if item.is_a?(String)
          in_scope?(definition) ? (read(item) || item) : item
        elsif item.is_a?(Hash) && items.is_a?(Hash)
          fold_object(item, items['properties'])
        else
          item
        end
      end
      folded.each_with_index.all? { |item, i| item.equal?(value[i]) } ? value : folded
    end

    def fold_object(object, properties)
      return object unless properties.is_a?(Hash)

      changed = nil
      object.each do |key, inner|
        folded = fold_declared(properties[key], inner)
        next if folded.equal?(inner)

        changed ||= object.dup
        changed[key] = folded
      end
      changed || object
    end

    def fold_responsive(overrides, type)
      return overrides unless overrides.is_a?(Hash)

      changed = nil
      overrides.each do |size_class, override|
        folded = override.is_a?(Hash) ? fold(override, type) : override
        next if folded.equal?(override)

        changed ||= overrides.dup
        changed[size_class] = folded
      end
      changed || overrides
    end

    def definitions
      @definitions ||= read_table('attribute_definitions.json')
    end

    def synonyms
      @synonyms ||= (read_table('type_synonyms.json')['synonyms'] || {})
    end

    def read_table(name)
      path = File.join(__dir__, name)
      File.exist?(path) ? JSON.parse(File.read(path, encoding: 'UTF-8')) : {}
    end
  end
end
