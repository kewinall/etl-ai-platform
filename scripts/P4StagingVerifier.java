import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.ResultSet;
import java.sql.Statement;
import java.util.Properties;

/** Independent, read-only check of one isolated P4 staging table. */
class P4StagingVerifier {
    private static int count(Statement statement, String sql) throws Exception {
        try (ResultSet result = statement.executeQuery(sql)) {
            if (!result.next()) throw new IllegalStateException("count missing");
            return result.getInt(1);
        }
    }

    public static void main(String[] args) throws Exception {
        if (args.length != 2 || !args[0].matches("stg_[0-9a-f]{32}") ||
                !(args[1].equals("csv") || args[1].equals("xlsx") || args[1].equals("bad_type"))) {
            throw new IllegalArgumentException("fixed staging table and case required");
        }
        String password = new BufferedReader(new InputStreamReader(System.in)).readLine();
        if (password == null || password.isEmpty() || password.length() > 128) {
            throw new IllegalArgumentException("credential unavailable");
        }
        Class.forName("com.vertica.jdbc.Driver");
        Properties properties = new Properties();
        properties.setProperty("user", "etl_ai_p0_verifier");
        properties.setProperty("password", password);
        properties.setProperty("TLSmode", "disable");
        properties.setProperty("ConnectionLoadBalance", "0");
        properties.setProperty("Label", "WS0059_P4_STAGING_VERIFY");
        String table = "etl_ai_p4_trial." + args[0];
        try (Connection connection = DriverManager.getConnection(
                "jdbc:vertica://vertica-lab:5433/AIServer", properties)) {
            connection.setReadOnly(true);
            try (Statement statement = connection.createStatement()) {
                statement.setQueryTimeout(20);
                int rows = count(statement, "SELECT COUNT(*) FROM " + table);
                boolean oracle;
                if (args[1].equals("csv")) {
                    oracle = rows == 2 &&
                            count(statement, "SELECT COUNT(*) FROM " + table +
                                    " WHERE c0001='1' AND c0004='123456789012345678901234567890123456.78' AND c0013='10.3'") == 1 &&
                            count(statement, "SELECT COUNT(*) FROM " + table +
                                    " WHERE c0001='2' AND c0002 IS NULL AND c0004 IS NULL") == 1;
                } else if (args[1].equals("xlsx")) {
                    oracle = rows == 3 &&
                            count(statement, "SELECT COUNT(*) FROM " + table +
                                    " WHERE c0001='2' AND c0007='' AND c0003='0.00'") == 1 &&
                            count(statement, "SELECT COUNT(*) FROM " + table +
                                    " WHERE c0001='4' AND c0007='北區'") == 1 &&
                            count(statement, "SELECT COUNT(*) FROM " + table +
                                    " WHERE c0001='3'") == 0;
                } else {
                    oracle = rows == 0;
                }
                if (!oracle) throw new IllegalStateException("staging value oracle failed");
                System.out.println("{\"case\":\"" + args[1] + "\",\"staging_rows\":" + rows +
                        ",\"value_oracle\":\"PASS\",\"final_write\":false}");
            }
        }
    }
}
