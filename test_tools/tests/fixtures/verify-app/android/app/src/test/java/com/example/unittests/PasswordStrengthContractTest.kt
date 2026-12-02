package com.example.unittests

import com.example.verifyapp.PasswordStrength
import org.junit.Assert.assertEquals
import org.junit.Test

class PasswordStrengthContractTest {
    @Test fun empty_is_none() {
        assertEquals("none", PasswordStrength.of(""))
    }

    @Test fun letters_only_is_weak() {
        assertEquals("weak", PasswordStrength.of("abcdefgh"))
    }

    @Test fun alnum_is_medium() {
        assertEquals("medium", PasswordStrength.of("abc12345"))
    }

    @Test fun alnum_symbol_is_strong() {
        assertEquals("strong", PasswordStrength.of("abc123!?wxyz"))
    }
}
