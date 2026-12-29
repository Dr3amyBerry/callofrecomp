package org.callofrecomp;

public final class AuthenticityTest {
    public static void main(String[] args) throws Exception {
        byte[] ours = "abc".getBytes("US-ASCII"), other = "abd".getBytes("US-ASCII");
        String digest = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad";
        if (!Authenticity.sha256(ours).equals(digest)) throw new AssertionError("SHA-256 must be lowercase hex");
        if (!Authenticity.official(new byte[][]{ours}, digest)) throw new AssertionError("our certificate is official");
        if (Authenticity.official(new byte[][]{other}, digest)) throw new AssertionError("another certificate is not");
        if (Authenticity.official(new byte[][]{ours, other}, digest)) throw new AssertionError("an extra signer is not");
        if (!Authenticity.CERTIFICATE.matches("[0-9a-f]{64}")) throw new AssertionError("malformed certificate digest");
        System.out.println("AuthenticityTest OK");
    }
}
